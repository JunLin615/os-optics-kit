# Finite targets, footprint and focus

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/finite-imaging.md)

Use the geometry functions separately on the crossings of **one** receiver. A saved crossing set suffices.
No function starts a trace, requests a full run or changes the input. Select counting, repeated crossings,
path families and view before passing the records. A single call includes every supplied row within the
optional window. For the separate optical analysis of a centred lens see [field points](field-points.md).

## A two-ray example

Two equally weighted rays cross a receiver at z = 4 mm. The target is the reflection of the object in a plane.
The measured centroid agrees with its transverse projection. The target still lies 2 mm beyond the receiver.
The two transverse axes reach their minimum errors at z = 5 mm and z = 7 mm.

```python
from os_optics_kit.observation.imaging import focus_scan, mirror_point, spot_metrics

board = {"center_mm": [0, 0, 0], "normal": [0, 0, 1]}
frame = {"id": "image", "center_mm": [0, 0, 4], "normal": [0, 0, 1],
         "u": [1, 0, 0], "v": [0, 1, 0]}
origin = [3, -2, -6]
assert mirror_point(origin, board) == [3, -2, 6]
rows = [
    {"observation_id": "image", "source_id": "P", "sample_index": i, "origin_mm": origin,
     "u_mm": 3 - s / 2, "v_mm": -2 - 3 * s, "power_W": 0.5,
     "direction_u": s / 3, "direction_v": 2 * s / 3, "direction_n": 2 / 3}
    for i, s in enumerate([-1, 1])
]
options = {"frame": frame, "board": board}
spot = spot_metrics(rows, options)["fields"][0]
assert spot["bias_uv_mm"] == [0, 0] and spot["target_normal_mean_mm"] == 2
fit = focus_scan(rows, {**options, "range_mm": [0, 4], "offsets_mm": [1, 2, 3]})["fields"][0]
assert fit["best_target_offset_uv_mm"] == [1, 3]
print(fit["best_target_plane_centers_mm"])
```

## Choose a reference

- `mirror_point(p, board)` uses the plane point `q = center_mm` and normalizes the supplied `normal` to n to compute
  p′ = p − 2n[n·(p−q)] in world millimetres. This is a geometric prediction. A finite optical system
  may give a different result.
- For a common target supply `target_uv_mm` in receiver coordinates or `target_mm` in world coordinates.
  To assign a target per source, use `targets`, such as `{"P": [3, -2], "Q": [0, 0, 6]}`.
  A pair is local and a triple is world. An absent source remains visible as `no_crossings`.
- For the reflected location of **each** recorded `origin_mm`, supply `board`. For a custom mapping, set
  `target_mm` or `target_uv_mm` on each row and omit the target options. A global option takes precedence.
  Omitting every mapping still permits centroid measurements. Set `board` to `null` to disable an
  automatically supplied mirror plane.
- World coordinates require the receiver's actual `frame`, with a centre and three orthonormal axes as above.
  Its optional `id` must agree with the observation. The normal points toward positive scan offsets.

## Read a field

`spot_metrics(rows)` needs only local `u_mm`, `v_mm` and nonnegative `power_W`. Each item of `fields`
groups a `source_id` and optional `field_id`. With `group_by_origin: true`, each exact launch position
gets its own group. `samples` counts distinct recorded sample indices within that group, so additional
spectral lines and branches add crossings without adding independent launch points. Missing indices give
an unknown count. Check the count before interpreting a narrow footprint.

| Output | Meaning |
| --- | --- |
| `centroid_uv_mm`, `sigma_uv_mm` | Power-weighted mean and population standard deviations along u and v. |
| `bias_uv_mm`, `target_rms_uv_mm` | Signed mean and RMS of crossing minus projected target, per axis. |
| `centroid_radius_mm`, `target_radius_mm` | Smallest transverse radius containing the specified fraction of accepted power about the centroid or each row's target. Set `fraction` in (0, 1]. The default 0.8 also gives `centroid_r80_mm` and `target_r80_mm`. |
| `target_normal_mean_mm`, `target_normal_rms_mm` | Mean signed displacement and RMS of world targets along the receiver normal. `target_3d_rms_mm` includes this component and both transverse errors. |
| `distortion_fraction` | For one projected point, centroid radius divided by ideal radius minus one. Both radii use `distortion_center_uv_mm` (default [0, 0]). Undefined at zero ideal radius. |

Radii accumulate the original positive powers in order of distance. Both sums use a common exact binary unit.
The enclosed share is rounded once to the precision of the requested fraction. Use the first enclosing radius
without interpolation. For radii of 1, 2 and 3 mm with powers of 1, 7 and 2 mW, R80 is 2 mm.
At 100%, every positive-power ray counts, however weak.

For moments alone, set `fraction` to `null` (Python `None`). This skips radius sorting and takes linear time.

`kind` describes positive-power origins in the records. Multiple origins give `extended`. Their spread
includes object size, while individually mapped errors measure registration. A point spread function
requires a single object point and adequate angular sampling. These geometric measures alone cannot
establish MTF, diffraction, scattering, instrument resolution or a resolved line-pair count.

The optional `window_mm` is a closed [u_min, v_min, u_max, v_max] rectangle. `window_excluded_W`
and `window_excluded_fraction` use the supplied field before cropping. Power never recorded by the
finite detector remains unknown. Empty and zero-power fields keep null widths. When positive-power
crossings lack targets, `unmapped_W` records their weight and the target metrics stay null.

## Scan a bounded region

`focus_scan` uses the requested increasing `range_mm` of signed offsets z from the receiver. For the u axis,
a crossing moves to u + z·direction_u/direction_n. The v axis follows the same rule. A world `direction`
and receiver frame can supply missing local components. Missing directions and grazing rays prevent a
fit for that field.

For each axis the fit minimizes the weighted sum of squared residuals over the closed interval.
`best_target_offset_uv_mm` minimizes error to each projected target. `best_centroid_offset_uv_mm`
minimizes spread about the moving centroid. Bound solutions are marked. A flat objective has no
unique optimum and returns a null offset. Only requested `offsets_mm` generate curve samples.
Use another list to refine a region.

This straight-line continuation assumes uniform space and a fixed sample. At each requested offset
`outside_window_W` reports how much originally admitted power would leave a supplied window.
New entrants, intervening optics, renewed clipping and vignetting require actual tracing.
