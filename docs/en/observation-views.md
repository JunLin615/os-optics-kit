# Compare observation windows on a finite receiver

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observation-views.md)

A receiver records crossings. A viewer accepts a subset of them. Use a direction distribution when the
eye position is unknown, or test one or more explicit windows. Every operation here reads supplied data
in memory. Changing a window, a threshold or a photometric normalization launches no rays.

## Start with one receiver

Pass rows from one observation plane, with the desired acceptance and first, last or all crossing policy
already applied. Repeated crossings contribute each recorded power under an all-crossings policy.
A row needs `power_W` for a power statistic. `in_view(row, view)` needs only the selected geometry.
Use `window(view).accepts` to compile the same predicate once for many rows.

Here are four synthetic crossings. The left pupil gets a larger signal even though the right pupil has
a higher signal fraction. The third pupil measures leakage outside the requested area.

```python
from os_optics_kit.observation.views import in_view, view_metrics, window

records = [
    {"observation_id": "image", "source_id": "panel", "sample_index": i, "sample_count": 4,
     "u_mm": x, "v_mm": 0, "direction_u": 0, "direction_v": 0, "direction_n": 1,
     "wavelength_nm": 500, "power_W": watts, "class": label}
    for i, (x, watts, label) in enumerate([(-1, 2e-6, "signal"), (-1, 1e-6, "other"),
                                         (1, 1e-6, "signal"), (3, 1e-6, "other")])
]
eye = {"kind": "pupil", "coordinates": "local", "center_mm": [-1, 0, 40],
       "normal": [0, 0, -1], "diameter_mm": 1}
assert in_view(records[0], eye)
accept = window(eye).accepts
assert len([r for r in records if accept(r)]) == 2
settings = {
    "views": [{"id": "left", **eye}, {"id": "right", **eye, "center_mm": [1, 0, 40]},
              {"id": "side", **eye, "center_mm": [3, 0, 40], "region": "outside"}],
    "main_classes": ["signal"], "min_power_W": 1.5e-6, "half_sample": True,
}
result = view_metrics(records, settings)
assert result["summary"]["weakest_id"] == "right"
assert result["summary"]["coverage"] == 0.5
assert result["summary"]["outside_max_power_W"] == 1e-6
```

## Choose the geometry

The default `coordinates` is `"world"` (DESIGN). Choose `"local"` for receiver coordinates
`(u, v, normal)`. A row can carry world `point_mm`, `direction`, or local `u_mm`, `v_mm`,
`direction_u`, `direction_v`, `direction_n`. For conversion, pass `frame` with `center_mm` and orthonormal
`u`, `v`, `normal`. Its optional `id` must match the selected receiver. Missing geometry in one view
leaves the other results available. The standalone predicate raises an error if it cannot decide.

| `kind` | Meaning and required geometry |
| --- | --- |
| `all` | Retain the selected crossings. This is the default for `view_metrics(rows)`. |
| `cone` | Propagation directions within `half_angle_deg` of `axis`. The half-angle spans 0° through 180°. |
| `slopes` | Closed `bounds` of `[min_xz, min_yz, max_xz, max_yz]` on signed slopes `dx/dz` and `dy/dz`. Choose `side` as `positive` (default, dz > 0) or `negative` (dz < 0). |
| `pupil` | A circular entrance pupil with `center_mm`, positive `diameter_mm`, and `normal` pointing back towards the subject. A ray must intersect its front face at a positive distance. |
| `camera` | A pupil plus an ideal circular field stop. `half_angle_deg` from 0° to 90° limits the angle between incident light and the **negative** pupil normal. |

For an angular band, set `inner_half_angle_deg` on a `cone`. Omitting it or using zero keeps the full
cone. A positive inner angle must be strictly below the outer angle. For instance, add
`"inner_half_angle_deg": 10` to a 30° cone to select (10°, 30°] directly. Pair it with a closed 10°
cone on the same directed axis to count each crossing once. Both edges use the same angular tolerance
of 8 × ulp(1) radians (about 1.8 × 10⁻¹⁵ rad). A crossing within that tolerance of a shared edge belongs
to the smaller cone. A band too narrow to resolve at this precision raises an error.

Band photometry uses the difference of the coaxial solid angles and of their absolute projections,
evaluated analytically with the band width to avoid cancellation. Each band's luminance uses its own
accepted power and extent. To combine disjoint bands over the same area, weight luminance by extent.
For repeated measurements at the same settings, average the separate estimates. An earlier angular
cut that removed part of a requested band limits its coverage, even when every surviving ray fits.

A pupil or camera projects the crossing along a straight, unobstructed continuation. This is a virtual
free-space comparison. Establish that the path is clear before interpreting it as a physical observation.
A recorded absorber blocks further projection on that ray. This approximation omits lens aberrations,
sensor response, accommodation, intervening reflections and stops.

Each view can have a unique `id` and a `region` of `inside` (default) or `outside`. The optional closed
`region_mm: [u_min, v_min, u_max, v_max]` is always a local spatial window on the receiver. A view-specific
`frame` or `region_mm` replaces that default for its view. Select `{"views": [], "direction_bins": [12, 24]}`
for a local histogram alone. It uses the common spatial window. `directions.occupied` gives zero-based
indices and weighted statistics for nonempty cells. Polar angle from the normal spans 0° to 180°.
Azimuth from u towards v spans 0° to 360°, with zero at either pole. The pole convention uses the same
roundoff tolerance as an axial cone of zero half-angle. Cell widths are given in degrees.

## Read the result

- `crossings` counts recorded events. `samples` counts distinct `(source_id, sample_index)` launches, shared
  across spectral lines and branches. `effective_samples` measures concentration of power across launches.
  Neither count establishes statistical independence. Missing identities leave the affected counts unknown.
  A separate scatter origin has its own launch sequence. `sequence_sources` maps sequence keys to source IDs.
  Copy the keys into `sample_counts` and `seeds` when supplying counts or comparing repeats. Each ordinary
  source uses its ID, escaping a leading `@` by doubling it. Scatter keys begin with `@[` and encode the
  source, surface, parent branch, spectral index and recorded line ordinal.
- `power_W` sums the supplied spectral and branch weights once. `input_share` divides by the power of all
  input rows on that receiver. Overlapping views remain separate.
- Use `main_classes` to choose which classified paths count towards the desired signal. Choose position
  and direction windows as appropriate. A reflection count alone cannot establish image quality.
  `main_power_W` and `main_share` report absolute signal and its share of window power. Missing histories
  give `unknown_power_W` and `main_bounds_W`. These bounds cover recorded power only. They exclude
  untraced scatter and clipped branches. `sampled_zero` means zero power in this sample.
- The summary uses signal power if classes were selected and total power otherwise. It reports
  the weakest inside view, min/max uniformity and, only with `min_power_W`, the fraction meeting that
  inclusive threshold. Missing inside power leaves those aggregates unknown. `outside_max_power_W`
  reports the largest **total** leakage in any outside view. All statements concern discrete test points.

## Check support by window

Each view has a `quality` record. `decision_supported` concerns all accepted power and
`main_decision_supported` concerns the selected signal. `issues` and `main_issues` explain limitations.
For example, a dozen wavelengths from a single launch cannot measure variation between launches.
No observed power, absent launch identities, one contributing launch, incomplete sampling or a missing
part of the window can leave a threshold undecided. More launches alone cannot establish convergence.
Recorded power and counts remain available even when an area or angular average lacks support.
Empty windows and windows extending beyond known coverage have no photometric estimate.

The observation runner supplies its selection context. For direct Python calls, describe any upstream
cuts in `options` after applying them to the rows. These flags describe the evidence and do not filter it.
Use `counted_only: true` for rows restricted to the active receiver and its acceptance angle,
`selection_region_mm` or `selection_view` for a prior crop, and `selection_unaccepted: true` for rejected
crossings alone. The receiver `frame` can include its `aperture` and `acceptance_half_angle_deg`.
Without information about earlier cuts the tool cannot infer missing coverage from the surviving points.

`summary.quality.inside_decision_supported` follows the inside summary's power basis.
`outside_decision_supported` and `outside_main_decision_supported` apply separately to the two outside maxima.
Each flag requires support from every view in its own group. A poorly sampled side view leaves an
independently measured central view intact.

## Optional area and angular normalization

Request `photometry: {}` for radiometric estimates. The response below is illustrative.

```python
from os_optics_kit.observation.views import view_metrics

ray = {"u_mm": 0, "v_mm": 0, "direction_u": 0, "direction_v": 0, "direction_n": 1,
       "wavelength_nm": 500, "power_W": 1e-6}
params = {
    "region_mm": [-1, -1, 1, 1],
    "views": [{"kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": 30}],
    "photometry": {"efficacy_lm_W": {"500": 200}, "calibration": "illustrative response"},
}
photo = view_metrics([ray], params)["views"][0]["photometry"]
assert photo["irradiance_W_m2"] == 0.25
assert 63.6 < photo["luminance_cd_m2"] < 63.7
```

The spatial denominator is the nominal area A of `region_mm`, converted to m². Choose a window covered
by the records. Accepted irradiance is power divided by A. Radiance uses geometric extent
G = ∫∫ |n · d| dΩ dA over the stated window, with unit receiver normal n and unit propagation direction d.
The absolute value counts both sides where admitted. Restrict the input and window to one side for
one-sided radiance. Geometry reports mean solid angle, mean projected solid angle G/A, effective projected
area G/Ω and G in m² sr. A cone uses an analytic integral. A slope rectangle uses its spherical polygon.
For a pupil or camera, explicitly set `photometry.quadrature` to `[n, r, a]` for midpoint integration on
n × n receiver cells, r equal-area pupil rings and a sectors per ring. Cost is proportional to n²ra.
Increase the counts in a separate call to check sensitivity. No refinement runs automatically.

The optional `efficacy_lm_W` table maps each contributing wavelength in nm to its
[luminous efficacy](https://cie.co.at/eilv/730) in lm/W. Spectral weights are already in `power_W`.
The sum of watts times efficacy estimates lumens. Dividing by G estimates [luminance](https://www.cie.co.at/eilvterm/17-21-050)
averaged over the window in cd/m². Missing spectral entries or geometry leave dependent fields unknown.
`calibration` records a supplied note. Absolute estimates depend on the source scale, spectral response,
path model, detector coverage and sampling. The calculations do not establish a hardware calibration.

## Optional sampling comparisons

`half_sample: true` compares full power with twice the power from the first half of each source sequence.
It requires the declared even launch count, from the rows or `sample_counts` keyed by source ID.
A small difference can occur by chance. It gives no confidence interval or convergence guarantee.

To require sampling evidence for a decision, put `sampling_policy` in the `options` of one `views`
check or in the options passed to `view_metrics`. The example limits below are illustrative. Omit
any or all of them to skip the corresponding checks.

```json
{
  "sampling_policy": {
    "min_samples": 10,
    "min_effective_samples": 8,
    "max_half_relative_difference": 0.1
  }
}
```

Each limit is inclusive. `min_samples` is a nonnegative integer counting distinct launches in the
window. `min_effective_samples` uses the power-weighted count (Σw)² / Σw², where w is
the total power of each distinct launch. `max_half_relative_difference` divides the absolute
half-sample difference by the full power for that same window and population. Both of these limits
accept finite nonnegative numbers. The last setting enables `half_sample` by default.
Explicit `half_sample: false`, missing sequence information or zero full power leaves that comparison
undecided. A count limit alone needs no half-sample calculation.

Read `quality.sampling_policy.total` for all accepted power and, with `main_classes`,
`quality.sampling_policy.main` for the signal. Each requested check reports its `threshold`, `value`,
and `state` (`met`, `missed` or `undecided`), with a `reason` when the value is unavailable. For example,
three signal launches with a relative difference of 1 miss both the launch and relative limits above.
The estimates and counts stay visible. A missed or undecided limit prevents a threshold decision and
by default excludes that quantity from search ranking. The signal fraction `main_share` needs support
for both signal and total power. Counts and other supported windows remain usable. The usual coverage
and evidence requirements still apply.

For repeated, separately randomized runs, pass the saved results to `compare_repeats`. The following
example uses synthetic values to show the interface.

```python
from os_optics_kit.observation.views import compare_repeats, view_metrics

runs = []
for seed, watts in [(7, 1e-6), (8, 2e-6), (9, 3e-6)]:
    sample = {"observation_id": "image", "source_id": "s", "sample_index": 0,
              "sample_count": 64, "power_W": watts}
    runs.append({"condition_id": "illustration-A", "seeds": {"s": seed}, "sample_counts": {"s": 64},
                 "result": view_metrics([sample])})
comparison = compare_repeats(runs)
assert comparison["repeat_count"] == 3
assert abs(comparison["views"][0]["relative_sd"] - 0.5) < 1e-12
```

Use the same `condition_id` only after establishing equal model, geometry, emitted spectra and power,
sample plan, receiver selection, crossing policy and filters apart from random seeds. The comparison
checks declared identities, source counts, distinct seeds across runs, receiver and view settings,
and relevant photometric settings. It cannot verify how the seeds were drawn.
Choose `metric` as `power_W` (default), `input_share`, `main_power_W`, `main_share`, or a photometry
field such as `main_luminance_cd_m2`. The output retains all values and uses sample standard deviation
with divisor n − 1. Relative deviation divides by the absolute mean. Missing values leave that view's
summary unknown. Set `independent: true` only if independent randomization was established. The reported
spread describes variation between runs, without assuming independent spectral lines or a hardware tolerance.

For several quantities use `options.metrics` in place of `options.metric`, e.g.
`["luminous_flux_lm","main_luminous_flux_lm","main_luminance_cd_m2"]`. Each list under
`metrics[quantity]` has the same per-view summaries as the single-metric result. Flux and brightness
are means of complete estimates for one source, even when the same source was traced with many seeds.
With independent repeats, `standard_error` is the sample standard deviation divided by √n.
To estimate uncertainty in a whole image, first integrate each run over that image. Tile errors
can be correlated. Changing only the grid must leave the full-image estimate unchanged.
