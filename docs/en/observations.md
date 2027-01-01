# Choose measurements for finite emitters and receivers

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observations.md)

Choose the question to answer. Operations work independently and can share one set of crossings.
If the physical design is missing, state the inputs you assumed. If the eye position is unknown, try a direction
distribution. Predictions for a real device also depend on the viewing geometry, spectrum, coatings and scatter.

| Question | Entry point | Evidence |
| --- | --- | --- |
| Where are the source, element and geometric image? | [placement, estimate, build](observation-arrays.md) | Signed normals, corners, mapping, local axes, openings and tiles |
| How much light arrived? | `power`, `flux`, `ledger` | Registered plane reading, selected sample power and system balance, each with its own denominator |
| How did light get there? | [records, paths, via](observation-paths.md) | Sources, launches, lines, branches, ordered crossings and disjoint class powers including unknowns |
| How does the image vary by field? | [spot, focus](finite-imaging.md) | Bias, spread, enclosed-power radii and best axial sections |
| What can the observer see? | [views, repeats](observation-views.md) | Directions, pupils, cameras, coverage, leakage, effective samples and window luminance |
| Is the pattern visible? | [chart, png](observation-charts.md) | Bars, dots, white and black fields, layer power, pixel pitch and contrast limits |
| How do alternatives compare? | [search](observation-search.md), [study](studies.md) | Baseline, conditions, constraints, worst fields, unresolved terms, costs and editable inputs |

## Start at any entry point

`os-optics-kit observe catalog` lists each operation's inputs, cost, accuracy notes and limits.
Use any of these commands as appropriate. A request resolves input paths relative to its containing file.
CLI destinations are relative to the current directory. Choose fresh output files or use `--overwrite` to
replace earlier outputs. Input files and saved run directories are protected.

```sh
os-optics-kit observe example channels --out request.json
os-optics-kit observe estimate request.json
os-optics-kit observe run request.json --checks placement
os-optics-kit observe plan request.json
os-optics-kit observe build request.json --out project.json --map faces.json
os-optics-kit observe run request.json --save evidence.json --out report.json
os-optics-kit observe run evidence.json --read-only --plane IMG --checks flux paths
```

- Other `example` choices include `placement`, `layers`, `views`, `photometry`, `chart` and `search`.
  The dimensions, reflectances and checks are editable.
- `checks: []` skips construction and tracing. A placement-only request never expands the lattice. For a board
  through q with unit normal n, the reflected reference for p is p′ = p − 2n[n·(p−q)].
  Finite depth and spacing can shift measured crossings away from this point.
- Choose `array` or `project`. A project can be a native object or a filename. The `run` command also accepts a
  native file with `--checks`. For multiple receivers the check's `plane` takes precedence over the request's
  `plane`, a unique target, an explicit image frame or a single registered plane. A missing target in a partial
  snapshot stays unavailable. Select the same receiver in Live, for example with `?observation_id=IMG`.
- `build` produces an independent, editable Project. `--map` keeps logical members, surface IDs, groups and
  frames in a separate file. Provide equivalent `groups` and `frames` on a request for a hand-built Project.
  A complete run for the viewer can be produced separately with `os-optics project run project.json --out-dir RUN`.
  A saved observation contains selected evidence only.

## Inspect light that reached a receiver

The native preview can show early launches that all miss a receiver with counted crossings.
Select the receiver by ID in Live to see sampled hits, or export a standalone interactive page.

```sh
os-optics-kit observe scene RUN --plane IMG --out hits.html
os-optics-kit observe scene evidence.json --plane IMG --limit 24 --out paths.html
os-optics-kit observe scene evidence.json --layout RUN --plane IMG --out assembly.html
```

Each command works independently and performs no tracing. A verified full RUN supplies geometry and
recorded hits. Evidence alone shows available rectangular or circular reference planes and sampled hits. Where
intermediate coordinates are missing, the view shows only the hit. Combining the files checks the
Project, Engine input, build, trace and scene integrity. Paths come from the evidence file alone.
Inspect either side along the receiver normal, filter by class and sample, or zoom to recorded events.

When tracing, add `--representatives 8` to `observe run request.json --save evidence.json` for up to
eight counted examples with coordinates. Some classes may be absent. Choose `--record events` for
detailed paths across many samples at a higher storage cost. Neither option triggers a trace by
itself or recovers omitted events from a saved file. Omitting both keeps the existing recording policy.

For a selection, pass a JSON file such as
`{"artifact":"evidence.json","plane":"IMG","select":{"classes":["one_each"]},"limit":12}` to `scene`.
The same `view` windows as in measurements are available. The display limit is 1 to 512 counted crossings,
default 32. Selection rotates among classes, preferring complete paths and distinct launches. Repeated
geometry can be shown once. Matches are counted before display sampling. With examples alone, matches
cover those examples only. Use measurement results for power, stray light and luminance.

## Several questions on one trace

```python
from os_optics_kit.observation import ObservationCache, evaluate, example, plan

q = example("layers")
q["array"]["monitors"] = [{"id": "entry", "center_mm": [0, 0, -2], "size_mm": [8, 8]}]
q["checks"] = [
    "power",
    {"kind": "flux", "id": "inside", "via": {"plane": "entry"}},
    {"kind": "paths", "options": {"representatives": 1}},
    {"kind": "spot", "select": {"classes": ["one_each"]}},
]
cache = ObservationCache()
print(plan(q, cache_dir=cache)["outputs"])
r = evaluate(q, cache_dir=cache)
print(r["cost"], r["checks"]["inside"]["coverage"])
q["mode"] = "read_only"
q["checks"] = [{"kind": "flux", "select": {"region_mm": [-1, -1, 1, 1]}}]
print(evaluate(q, cache_dir=cache)["cost"]["traces"])
```

Use distinct `id` values for repeated checks. By default sampled operations read all counted crossings.
Set `counted: false` to include every crossing, or `select: {"counted": false}` to isolate only uncounted rows.
`crossing` can be `first`, `last` or `all`, resolved on the same plane before counting or window selection.
`via` requires an earlier visit on one trace and accepts its own `plane`, `crossing`, `counted`, `select`
and `view`. Several descendants can share an earlier visit. Only destination power contributes. A path with
no earlier selected crossing and a path missing its predecessors are distinct. Neither alone proves a bypass.

`one_each` means one reflection on each specified group. Use position and viewing geometry to decide which
samples represent the desired image. `power` includes beams and sampled sources. Request
`"options":{"bounds":true}` on power to allow additional work for bounds on untraced light. `flux` sums the
selected sampled rows. A transparent monitor can see repeat visits. Never add readings across monitors to
obtain a system balance.

For a lower bound, `power` keeps the field's `value_basis` and its omissions. A threshold decision can
remain undecided. `evidence.recorded_limits` summarizes recorded plane limits. Where available,
`global_terminated_out_of_model_W` is power stopped outside the model across the system. Do not assign
it to a particular window. Missing terms remain unknown. Reading a saved run still yields available
crossings and power when optional event history is absent.

## From luminance to a viewing window

`observe source lamp.json` accepts the following input. The two spectral lines illustrate the units. Use measured
or explicitly assumed band-integrated relative radiant powers and the corresponding luminous efficacy in lm/W.

```json
{
  "size_mm": [4, 3], "luminance_cd_m2": 800, "calibration": "illustrative",
  "spectrum": [
    {"wavelength_nm": 510, "relative_power": 2, "efficacy_lm_W": 350},
    {"wavelength_nm": 600, "relative_power": 1, "efficacy_lm_W": 430}
  ]
}
```

For a uniform one-sided Lambertian rectangle the emitted luminous flux is πLA with A in m².
Remove previous `power_w`, `wavelength_nm` and `spectral_lines`, then merge the returned `source` into
`array.source`, retaining pose, seed and sample count. Put the returned `photometry` in the views check's
`options.photometry`. `observe example photometry` shows the complete arrangement for one wavelength.
Window-averaged luminance is the received lumens divided by ∫∫|n·d| dΩ dA. Give area, direction, projected
solid angle and effective samples for both the total and selected signal. A color name leaves the spectrum
open. For a sparsely sampled window, choose independent repeats or report limited evidence.

## Replay, budgets and conclusions

- `artifact` reads checksummed observation evidence. `run` verifies a native run. Both inputs measure the
  saved snapshot. Include the Project to check the physical inputs. Inspect `saved_scope` and `evidence_gaps`
  in the plan. Legacy files can supply receiver power and directions even when path history is absent.
  Display paths cannot recover unrecorded reflections.
- `record` defaults to `auto`. Alternatives are `none`, `summary`, `crossings` and `events`. For a summary and
  a few examples use `{"detail":"summary","representatives":3}`. Capping history retains native counts and power.
- `--cache-dir DIR` enables reuse on self-contained projects. There are no default disk writes. Changing
  thresholds, analysis windows or the selection of recorded planes may reuse evidence. Changes to geometry,
  sources, sampling, engine, groups or required detail can need a new trace. External pattern and catalog inputs
  bypass automatic reuse. `--read-only` or `"mode":"read_only"` prohibits tracing even on a miss.
- Optional `budget` keys are `max_traces`, `max_samples`, `max_crossings`, `max_storage_bytes`, `time_limit_s`
  and `max_memory_mib`. Traces include a fluorescence or Raman excitation pass. Samples count declared launch
  positions, with spectral launches reported separately. The crossing cap affects detailed history. Storage
  covers evidence and disk cache written in this call. Report files are separate. Time and process memory
  use checkpoints. Scatter, branching and probes can add work. Set `reference_cost` to a comparable pilot's
  `cost` for an order-of-magnitude estimate. Search also offers `--workers` and `--resume`.
- Exit 0 means completed, 2 indicates incomplete checks or storage, and 4 indicates usage or input errors.
  Check `status`, `applicability`, `coverage`, `identity.currentness` and `decision` separately. A check may add
  `"test":{"path":"power_W","min":0.00001}`. Measurements remain available without thresholds.
  Limited, stale or inapplicable evidence cannot certify a limit. Meeting a power target alone cannot
  establish image quality.

## Interpreting stored measurements

- A window with no samples still has a recorded sum of zero. Test `samples` to confirm the count.
  A sampled flux or path-class power or share needs contributions from at least two distinct launches for
  a threshold decision. This minimum does not establish convergence.
- `coverage.model_limits` names Engine validity findings affecting the selected light. For example, an
  out-of-range coating angle leaves the computed estimate available but prevents certification. Other
  receivers and spectral lines can still be assessed separately.
- When checking a saved measurement against a supplied Project, a different Engine build leaves its values
  available with `unverified` currentness. Generated group roles allow resizing an array. Reassigning mirrors
  explicitly changes the comparison conditions. Keep the axes, groups and board consistent between selection
  and statistics within one operation. A known mismatch in input or trace identity prevents a cross-plane match.
