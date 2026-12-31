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

## Four independent operations

- `crossing_stats(rows)` sums recorded `power_W`, already weighted by spectrum and branch. `crossings`
  counts supplied visits, `samples` counts distinct (source, launch sample) pairs, and `branches` also uses
  the spectral index and path ID. Missing identities give `null` for the corresponding count. Multiple
  monitors or duplicate native row identities in one sum raise an error.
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
| `classes`, `orders` | List of class names or a pair of exact counts |
| `entry_surface_ids` | First physical interaction matches a listed surface |
| `surface_ids`, `owner_ids`, `groups` | Any interaction matches, possibly different hits for different filters |
| `sequence` | Exact ordered physical sequence. Each step is a surface ID or an object matching any supplied combination of `surface_id`, `owner_id`, `group`, `kind` and `event`. An empty list requires no hits |

Missing evidence that could change a selection raises `ValueError` for that call. Include `unknown` in
`classes` to retain unclassified rows, or choose `missing="exclude"` to keep only proven matches. Inspect
`coverage.unknown_power_W` and `coverage.unchecked_bypass_crossings` before filtering.

`path_metrics` accepts a list of `group_by` dimensions. Choose `class`, `orders`, `sequence` (ordered
surface ID and interaction kind pairs), `groups`, `entry_surface_id`, `kinds`, `surface_ids`, `owner_ids`,
`events` (event names), `source_id`, `sample_index`, `spectral_index`, `wavelength_nm`, `path_id`,
`crossing_index`, `termination`, `termination_surface_id`, `counted`, `on_area` or `accepted`.
`groups` in the result lists the buckets and their keys. `representatives` keeps up to that many highest
power records per class, resolving ties by launch and crossing identity. It does not affect statistics.

Work scales with crossings and recorded interactions. Identity sets and sequence groups cost memory.
Use `crossing_stats` alone when order does not matter. Ten spectral lines sharing 32 launch positions can
give 320 records and still only 32 distinct samples. `effective_samples` is the reciprocal sum of squared
power fractions after pooling by launch identity. It measures weight concentration and is undefined at zero
power. Estimate convergence separately with a suitable sampling study, especially for rare paths.
