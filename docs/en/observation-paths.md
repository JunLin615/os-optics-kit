# Which paths reached the receiver?

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observation-paths.md)

Choose a single receiver and the crossing convention for the question. These Python tools read the supplied
rows in memory and start no trace. Use Engine sample history for a physical event sequence. A run with
crossings alone can establish power, sample identities and positions. Display rays cannot fill in missing
interactions.

## Measure only what you need

This synthetic example gives the same total number of reflections to two different paths. Each incidence
on an orthogonal pair flips the corresponding local direction component. Hitting the same wall group twice
leaves that component unchanged.

```python
from os_optics_kit.observation.paths import crossing_stats, path_metrics, select

x = {"surface_id": "strip/1", "kind": "reflection", "groups": ["X"]}
y = {"surface_id": "strip/2", "kind": "reflection", "groups": ["Y"]}
rows = [
    dict(observation_id="screen", source_id="lamp", spectral_index=0, sample_index=i,
         path_id=f"lamp#0.{i}", counted=True, power_W=p, events=hits)
    for i, (p, hits) in enumerate([(0.5, [x, y]), (0.25, [x, x]), (0.125, [])])
]
summary = path_metrics(rows, {"group_by": ["orders"], "representatives": 1})
assert summary["total"]["samples"] == 3
assert summary["classes"]["one_each"]["power_W"] == 0.5
assert summary["classes"]["even"]["power_W"] == 0.25
assert summary["coverage"]["partition_residual_W"] == 0

picked = select(rows, {"sequence": [{"group": "X"}, {"group": "Y"}]})
assert crossing_stats(picked)["power_W"] == 0.5
assert picked[0]["class"] == "one_each"
```

With an Engine `SampleHistory` configured for `crossings` or `events`, take rows from
`evaluation.sample_history["crossings"]`. Inspect its top-level `truncated`, `trace_budget_reached`,
`coverage` and `sinks` to identify missing rays, power of unknown status and untraced contributions.
For one monitor, `crossing_index == 0` selects first visits and `is_last` selects last visits in the branch
tree. Apply these flags before any acceptance window. The shared parent visit appears once. Two children may
each have a last visit. For a detector reading also require `counted`. Adding every visit to a transmitting
monitor measures repeated crossing power. Keep the monitor totals separate.

## Independent operations

- `crossing_stats(rows)` sums recorded `power_W`, already weighted by spectrum and branch. `crossings`
  counts supplied visits, `samples` counts distinct (source, launch sample) pairs, and `branches` also uses
  the spectral index and path ID. Missing identities give `null` for the corresponding count. Multiple
  monitors or duplicate native row identities in one sum raise an error. Each beam scatter origin has its
  own launch sequence. Preserve the scatter surface, parent beam, spectral index and native line ordinal.
- `classify(row, options)` labels one crossing from its physical interactions. Diagnostic crossings do not
  increment reflection counts. `axes` names the two disjoint groups in order, by default `["X","Y"]`.
  `surface_groups` maps group names to lists of exact surface IDs. It replaces memberships for the specified
  names and preserves other labels. Use this to add the IDs of one cell as a group.
- `select(rows, options)` returns matching copies annotated with `class` and the two reflection `orders`.
  It applies only the filters supplied. Use the resulting rows for views, chart rendering or another selection.
- `path_metrics(rows, options)` accounts for every supplied crossing in `total` and once in `classes`.
  Each observed class has its own counts, W and `share` of the supplied power. A zero denominator leaves
  the share undefined. Missing classes are omitted. The optional `group_by` partitions the same power again.
  Keep these two partitions separate. A branch or sample may be represented in several buckets.

All options dictionaries may be omitted. `classify`, `select` and `path_metrics` share `axes`,
`surface_groups` and optional `board`. Pass the same settings to repeat a measurement on the original rows.

## Interpret an order

| Class | Evidence at the crossing |
| --- | --- |
| `one_each` | Exactly one reflection from each chosen group |
| `other_odd` | Both counts odd, at least one above one |
| `x_only`, `y_only` | Only the first or second count is odd |
| `even` | Both counts even and at least one nonzero |
| `zero` | No reflection recorded, with no proven bypass. Transmissions are possible |
| `bypass` | Uninterrupted segment spans the board depth and misses its closed box |
| `other` | A reflection carries group labels outside the chosen pair only |
| `unknown` | Absent or incomplete history, ambiguous or unassigned reflection, or unresolved interaction |

An empty event list is evidence for no physical interactions. An absent list cannot establish that. For
ideal planar mirrors with orthogonal normals, reflection orders `Nx` and `Ny` multiply the corresponding
local direction components by `(-1)^Nx` and `(-1)^Ny`. Check position and viewing conditions separately to
identify an image. For a folded, refracting or curved system, use the recorded sequence, directions and
positions. `orders` can still count the chosen groups on an `other` path that also met a third reflector.

Provide the board frame in design millimetres, with perpendicular unit axes, full width and height, and
depth limits along its normal. Only an event-free segment with known endpoints on opposite sides can
prove a bypass. This sloped segment intersects the front of the finite box but misses the middle sheet.

```python
from os_optics_kit.observation.paths import classify

board = dict(center_mm=[0, 0, 0], u=[1, 0, 0], v=[0, 1, 0], normal=[0, 0, 1],
             size_mm=[2, 2], z_range_mm=[-1, 1])
ray = dict(origin_mm=[0, 0, -2], point_mm=[3, 0, 2], events=[])
assert classify(ray, {"board": board}) == "zero"
assert classify(ray, {"board": dict(board, z_range_mm=[0, 0])}) == "bypass"
```

## Select, group and inspect

Independent filters combine by intersection. Lists of alternatives within one filter accept any member.

| `select` options | Selection |
| --- | --- |
| `observation_ids`, `source_ids`, `path_ids`, `terminations` | Lists of exact names |
| `sample_indices`, `spectral_indices`, `crossing_indices` | Lists of nonnegative indices |
| `counted`, `on_area`, `accepted` | Boolean flags |
| `wavelength_nm`, `region_mm` | Closed ranges `[min,max]` and `[umin,vmin,umax,vmax]` in receiver coordinates |
| `projected_region` | A parallel section with optional region and finite rectangular openings, as below |
| `classes`, `orders` | List of class names or a pair of exact counts |
| `entry_surface_ids` | First physical interaction matches a listed surface |
| `surface_ids`, `owner_ids`, `groups` | Any interaction matches, possibly different hits for different filters |
| `sequence` | Exact ordered physical sequence. Each step is a surface ID or an object matching any supplied combination of `surface_id`, `owner_id`, `group`, `kind` and `event`. An empty list requires no hits |

Missing evidence that could change a selection raises `MissingEvidence` (a `ValueError`) for that call. Include `unknown` in
`classes` to retain unclassified rows, or choose `missing="exclude"` to keep only proven matches. Inspect
`coverage.unknown_power_W` and `coverage.unchecked_bypass_crossings` before filtering.
To distinguish unresolved exclusions from a measured zero, pass an empty dictionary as the keyword
`coverage` to `select` for one receiver. It receives `unresolved_crossings` and `unresolved_power_W`
in the same pass. The power is `null` if any excluded unresolved row lacks a measured weight. Rows
definitively outside another filter do not count as unresolved.

`path_metrics` accepts a list of `group_by` dimensions. Choose `class`, `orders`, `sequence` (ordered
surface ID and interaction kind pairs), `groups`, `entry_surface_id`, `kinds`, `surface_ids`, `owner_ids`,
`events` (event names), `source_id`, `sample_index`, `spectral_index`, `wavelength_nm`, `path_id`,
`crossing_index`, `line_index`, `scatter_surface_id`, `parent_path_id`, `termination`, `termination_surface_id`,
`counted`, `on_area` or `accepted`.
`groups` in the result lists the buckets and their keys. `representatives` keeps up to that many highest
power records per class, resolving ties by launch and crossing identity. It does not affect statistics.

Work scales with crossings and recorded interactions. Identity sets and sequence groups cost memory.
Use `crossing_stats` alone when order does not matter. Ten spectral lines sharing 32 launch positions can
give 320 records and still only 32 distinct samples. `effective_samples` is the reciprocal sum of squared
power fractions after pooling by launch identity. It measures weight concentration and is undefined at zero
power. Estimate convergence separately with a suitable sampling study, especially for rare paths.

## Test a nearby mask without re-tracing

Use this local approximation only over a known clear, homogeneous segment with no intervening interactions.
The signed offset runs along the receiver normal. For local direction `(du,dv,dn)`, the projected point is
`(u,v) + offset_mm * (du,dv) / dn`. Obtain its coordinates with `projected_uv`. A `projected_region`
filter uses those coordinates to choose rows and retains their original receiver positions and powers.
It does not simulate the light that a changed mask could admit, redirect or scatter.

```python
from os_optics_kit.observation.paths import projected_uv, select

row = dict(observation_id="gate", u_mm=0.99, v_mm=0.25, direction_u=0.6,
           direction_v=0, direction_n=0.8, absorbing=False)
mask = dict(offset_mm=0.05, region_mm=[-1, -1, 1, 1])
assert abs(projected_uv(row, mask["offset_mm"])[0] - 1.0275) < 1e-12
assert not select([row], {"projected_region": mask})
holes = dict(pitch_mm=[2, 3], opening_mm=[0.8, 1], counts=[4, 3], center_mm=[0, 0])
assert select([row], {"projected_region": {"offset_mm": 0.05, "apertures": holes}})[0]["u_mm"] == 0.99
```

Use `region_mm`, `apertures`, or their intersection. The default offset is zero. The finite array has
`counts` openings separated by `pitch_mm`, each with full `opening_mm` width and height. Supply a scalar
or a pair for each. Optional `center_mm` locates the whole array, including even counts, and defaults to
the origin. Optional `azimuth_deg` rotates the openings and lattice from +u toward +v about that centre.

Use one receiver. A nonzero offset needs a known direction with `abs(dn) > 1e-12`. Extrapolation along
the ray requires a transparent crossing. Use the recorded receiver's `absorbing`, `absorbing_extent` and
`on_area` values when available. The optional `absorbing` setting is a fallback only for missing receiver
information. A recorded absorber on the ray cannot be overridden. A reverse projection cannot extend past
a known previous physical event or launch. A missing or blocked segment raises an error for this selection,
or the row is omitted with `missing="exclude"`.

## Link a receiver selection to another monitor

Use `join_paths` on two lists from the **same trace**, each confined to one plane. Select first or last
visits explicitly if a branch can pass a monitor repeatedly. The return value identifies the input planes,
the original row indices for each matching pair and the reason for each unmatched row. The join preserves
input order on the left. Use either side for its own measurements.

```python
from os_optics_kit.observation.paths import join_paths

launch = dict(source_id="lamp", spectral_index=0, sample_index=7, path_id="lamp#0.7")
image = [dict(launch, observation_id="image")]
gate = [dict(launch, observation_id="gate")]
report = join_paths(image, gate)
assert report["matches"] == [{"left": 0, "right": 0, "basis": "path_id"}]
assert not report["unmatched_left"] and not report["unmatched_right"]
```

By default each match requires the same launch source, sample index, spectral index and branch ID. Separate branches
remain separate, including a parent and child. The operation leaves ambiguous visits unmatched. A legacy
file lacking branch IDs needs independent evidence that a given launch and spectral line could have produced
only one branch. In that case explicitly pass `assume_unbranched=True`. Such pairs still require one unique
visit on each side and carry `basis="assumed_unbranched"`. A unique row alone cannot prove that assumption.
The correspondence does not recover missing interactions, direction flips or order of arrival.

### Look back through a split

For a directional question, pass `history=` with the Engine sample history or its **unfiltered**
`crossings` list. Record at least two selected monitors at `crossings` or `events` detail. Check that
the history includes both requested monitors. Choose the downstream visits on the left. Supply the
eligible earlier visits on the right, applying `on_area`, `counted` or a window explicitly.

```python
from os_optics_kit.observation.paths import join_paths

source = dict(source_id="lamp", spectral_index=0, sample_index=7, row_index=0)
gate = dict(source, observation_id="gate", path_id="parent", parent_path_id=None, counted=True,
            preceding_observation_id=None, preceding_row_index=None)
monitor = dict(source, observation_id="watch", path_id="parent", parent_path_id=None, counted=False,
               preceding_observation_id="gate", preceding_row_index=0)
image = dict(source, observation_id="image", path_id="child", parent_path_id="parent", counted=True,
             preceding_observation_id="watch", preceding_row_index=0)
history = {"crossings": [gate, monitor, image]}
accepted = [r for r in history["crossings"] if r["observation_id"] == "gate" and r["counted"]]
result = join_paths([image], accepted, history=history)
assert result["matches"] == [{"left": 0, "right": 0, "basis": "preceding", "hops": 2}]
```

Each left crossing links to its nearest selected right ancestor via `preceding_observation_id` and
`preceding_row_index` for the same source, line and launch sample. Keep uncounted and intermediate
visits in the full table. `hops` counts recorded links, including repeated visits. Several children
can refer to the same parent. Use distinct right indices to total power at the earlier monitor.

The result distinguishes a complete chain with no selected ancestor (`status="unmatched"`) from
insufficient evidence (`status="unresolved"`), such as a missing row, an ambiguous identity, an
inconsistent return order or a cycle. Missing links never fall back to an unbranched assumption. Neither
status proves the ray bypassed a physical aperture. The index takes space proportional to the supplied
crossings and each search follows the recorded prefix of one visit.
