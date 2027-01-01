# Test charts on a finite receiver

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observation-charts.md)

Use `chart_metrics` to compare a test pattern at the source with the light arriving in a local
receiver window. It reads selected crossings only. Change a pattern, pupil selection or window
on the same ray data without another trace, provided the recorded data cover the new selection.
Apply the pupil and crossing filters before calling this function. For a field-angle image
through a lens, see [Geometric image simulation](image-simulation.md).

## Run an editable example

The example describes a finite emitter and two layers of mirrors. Inspect the request and the
work estimate, or go directly to the measurement. PNG export is optional.

```sh
os-optics-kit observe example chart --out request.json
os-optics-kit observe plan request.json
os-optics-kit observe run request.json --out report.json --save crossings.json
os-optics-kit observe png report.json --layer composite --out chart.png
```

To try a horizontal chart with no new trace, replace the top-level `array` entry in a copy of
the request with `"artifact": "crossings.json"`, set the chart's `pattern` to `horizontal` and
run the copy with `--read-only`. Keep the same plane, optical design and sampling.

## A two-pixel check

Here each pixel receives one launch. The source coordinate selects the attenuation.
The receiver coordinate decides which pixel gets the power.

```python
from os_optics_kit.observation.charts import chart_metrics

source = {"center_mm": [0, 0, -10], "u": [1, 0, 0], "v": [0, 1, 0], "size_mm": [2, 1]}
rows = [{"origin_mm": [x, 0, -10], "u_mm": x, "v_mm": 0, "power_W": 0.5,
         "source_id": "screen", "sample_index": i, "class": "intended"}
        for i, x in enumerate([-0.5, 0.5])]
options = {"size_mm": [2, 1], "shape": [1, 2], "source": source, "maps": True,
           "pattern": "vertical", "pitch_mm": 2, "dark_fraction": 0.2,
           "layers": {"main": ["intended"]}, "black_power_W": 0.01}
chart = chart_metrics(rows, options)
assert chart["maps_W"]["composite"] == [[0.1, 0.5]]
assert chart["contrast"]["chart_white_black_ratio"] == 5
assert chart["contrast"]["field_white_black_ratio"] == 100
```

The signed bar modulation is about 0.667. This example assumes matching local coordinates.
For a planar mirror reference, supply the `source`, `board` and `image` frames independently.
For a plain power map, `chart_metrics(rows, {"size_mm": [2, 1], "maps": True})` also works on
older crossings with just `u_mm`, `v_mm` and `power_W`.

Set `contrast` to false to skip the reference geometry, mask, comparison of black and white
states and all other contrast estimates. The source pattern still weights the recorded power.
With `maps` also off, this path visits the crossings without iterating over every detector pixel.

## Input and scope

- Select one plane and a consistent crossing policy, path set and observation condition. Each row
  contributes its recorded `power_W` once, including any spectral or branch weight already applied.
  The same launch can cross a transparent monitor more than once. Selecting every crossing integrates
  every passage. Use the same policy for both states of a field comparison.
- Trace a suitable all-white baseline. The virtual chart multiplies each crossing by one in bright
  regions and by `dark_fraction` in dark regions (0 to 1, default 0). It preserves the angular and
  spectral distributions and all optical interactions at a given emission point. It cannot restore
  missing illumination or simulate a drive-dependent emission law. Retrace a changed source model
  when that dependence matters.
- The default `pattern` is `white`. Both `white` and `black` are uniform virtual settings.
  A spatial pattern uses a single source, its `center_mm` and orthonormal axes `u`, `v` in design
  coordinates. It also needs the actual `origin_mm` of every positive-power crossing in the window.
  `source.size_mm` bounds the reference footprint. The result reports the largest distance of
  those launches from the source plane. A point emitter cannot sample an entire target.
- `size_mm` is the detector width and height, defaulting to `image.size_mm`.
  `center_uv_mm` defaults to [0, 0]. `shape` is [rows, columns], by default [32, 32].
  Detector coordinates run right along +u and up along +v. The first row is at the top. Bins include
  their lower u and v edges. The outermost bins also include the high boundary of the window.
- `image_to_source` accepts a 2 × 3 affine matrix multiplying [u, v, 1] in mm. This explicit map
  takes precedence. Otherwise, with `board.center_mm`, `board.normal` and an image frame
  (`center_mm`, `u`, `v`), each detector pixel center is mirrored across the board and projected
  orthogonally onto the source. Check `mapping.max_plane_mismatch_mm`, the largest source-plane
  residual at the four window corners. Without a board or affine map, the recorded assumption is
  `assumed_same_uv`. The reference is independent of the ray distribution.

## Pattern options

`offset_mm` translates a pattern in the source plane. The default is [0, 0].
The reported `source_roundoff_mm` and `edge_roundoff_mm` account for coordinate roundoff
at the emitter and pattern boundaries after a change of frame.

| Pattern | Source coordinates after subtracting the offset |
| --- | --- |
| `vertical`, `horizontal` | Bright stripes along v or u. The bright part starts at zero and repeats every positive `pitch_mm` in u or v. `duty` is the bright fraction of a period, default 0.5. |
| `grid`, `dots` | Union of the two stripe sets, or circular dots at integer multiples of `pitch_mm` with diameter `duty × pitch_mm`. |
| `checkerboard` | Squares of side `pitch_mm / 2`. The square immediately above and right of the origin is bright. |
| `split` | Bright for u ≥ 0. |
| `mask` | A rectangular `mask` array of 0 and 1 spanning `source.size_mm`. Row zero is at +v. A translated bitmap leaves a dark margin. |

## Read the evidence

`power_W.baseline` integrates unmodified crossings in the window. After attenuation, `composite`
equals the sum of the available `main`, `ghost`, `background` and `unassigned` layers. Supply disjoint lists of
`class` labels in `layers` to assign those contributions. Unknown and unmapped paths remain
`unassigned`. For a layer that was never selected or lacks classification evidence, power is null
and its map is omitted. When `layer_scope.status` is `partial`, the observed contributions are
lower bounds within the selected records. `unknown_power_W` gives the unclassified portion.
A layer name states your selection. Check whether the light actually reaches its
intended image region. These maps describe geometric power at a receiver. A pupil filter gives a
pupil-conditioned map. A camera prediction would also require its optics and sensor response.

- `chart_white_black_ratio` divides the mean W/mm² in the bright reference region by that in the
  dark region. Means use the full area of their reference pixels, including empty bins. The
  `outside` region lies beyond the specified source footprint. Each region reports its area,
  power and how many pixels received baseline power.
- For bars, `line_pair_modulation` is the signed difference of the same two means divided by their
  sum. Negative values indicate reversal relative to the reference. Crop the window to measure a
  local patch. The frequency vector in cycles per detector pixel is given for u and v. The result
  withholds modulation when either component exceeds 0.5 in magnitude. A sampled square-wave
  response alone cannot establish [MTF](mtf.md), diffraction performance or measured resolution.
- `field_white_black_ratio` divides the baseline window power by a separate full-black measurement
  in the same window. Provide either `black_rows` or an integrated `black_power_W` from a comparable
  setting. A virtual black pattern alone supplies no such evidence. With a declared positive
  `black_floor_W`, black power at or below this floor gives only `field_ratio_lower_bound`.
  Missing data or an unresolved denominator give a null ratio and a reason.
- `sampling` distinguishes contributing crossing locations from unique emitted samples, counted by
  (`source_id`, `sample_index`) across wavelengths and branches, when available. Check baseline
  coverage, clipping and sensitivity to pixel pitch and sample count before interpreting contrast.
  No refinement or convergence check runs automatically.

## Optional image output

Set `maps` to true for `maps_W` (linear watts per pixel) and `reference_mask` (1 bright,
0 dark, null outside). This adds storage proportional to the pixel count. The preview helper
uses the Kit's `image` extra. It returns PNG bytes without writing to disk.

```python
from pathlib import Path
from os_optics_kit.observation.charts import chart_png

Path("chart.png").write_bytes(chart_png(chart))
Path("ideal.png").write_bytes(chart_png(chart, "reference"))
```

Select any power layer by name. All previews of one chart use the same baseline peak and sRGB
encoding. Use one explicit `peak_W` for comparisons at equal pixel area. Pixels without baseline
support are transparent. In the reference, transparency marks the area outside the source.
