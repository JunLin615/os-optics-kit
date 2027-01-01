# Select the evidence the question needs

Use `os-optics-kit observe example NAME --out Q.json` with layers, channels, chart, views or search.
Run `os-optics-kit observe run Q.json --save E.json --out R.json`, or `observe search` for a search plan.
The array examples declare arbitrary geometry. Replace the parameters with known inputs. An absent project
or eye position still permits a conditional example. Separate observed defects from proposed checks.

## Measurement requests

Choose any subset and repeat a kind with a different id. The following is a checks list, in mm.

```json
[
  {"kind":"paths","options":{"group_by":["orders"],"representatives":1}},
  {"id":"bundle","kind":"spot","select":{"classes":["one_each"]}},
  {"kind":"focus","select":{"classes":["one_each"]},"options":{"range_mm":[-2,2]}},
  {"kind":"views","options":{"views":[{"id":"eye","kind":"pupil",
   "center_mm":[0,0,30],"normal":[0,0,-1],"diameter_mm":4}],"main_classes":["one_each"]}}
]
```

- paths counts physical interactions. In two perpendicular families the transverse signs follow reflection
  parity on each axis. `one_each` means one reflection per axis. `other_odd`, `x_only`, `y_only`, `even`, `zero`,
  `bypass`, `other` and `unknown` remain separate. Match spatial and viewing conditions before calling a family
  the main image. Straight-through and untraced light have different meanings. Use `ledger` for losses.
- spot compares each launch with its own reflected point when a board is supplied. For other systems give
  `target_uv_mm` or `targets` by source ID. Distinguish centroid spread from target error. An extended image
  includes object size. A normal error can reveal a tilted receiver. focus assumes straight continuation.
- views accepts a cone, direction slopes, pupil or camera. For unknown eye positions a direction histogram
  can use `{"direction_bins":[12,24],"views":[]}`. Never label W or a power fraction cd/m². State spectral
  calibration, projected area and solid angle. Use the sampled and admitted counts, including shared spectra.
  See `tools/observe/photometry.md` for luminance and `tools/observe/scope.md` for upstream filters.
- chart applies patterns to known source positions. Set `"contrast":false` to skip contrast measurements.
  For PNG use `"maps":true` and
  `os-optics-kit observe png R.json --layer composite --out chart.png`. Report empty pixels, black limits,
  pixel pitch and sampling. Geometric modulation and encircled-energy radius are distinct from measured MTF.

## Repeats

`os-optics-kit observe repeats file.json` takes `repeats` rows with the same `condition_id`, per-source `seeds` and
`sample_counts`, and the views check's `result`. Set `options.metrics` to e.g.
`["main_luminous_flux_lm","main_luminance_cd_m2"]`. Average repeat estimates of the same light.
For whole-image uncertainty, integrate each run first. Only declare `independent` for independent runs.

## Candidate comparison

`os-optics-kit observe example search --out S.json` creates a modifiable scan with a baseline, selected power
and width. `os-optics-kit observe search S.json --directory trials --out comparison.json` keeps candidates.
Choose terms and constraints for the actual objective. For clarity with residual light compare absolute useful W,
off-target W and spread under common conditions. A larger fraction after blocking most light can be misleading.
Include the least favorable requested view and the effect of finite sampling. Keep unresolved metrics separate.
