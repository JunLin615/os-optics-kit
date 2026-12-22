# Grouped tolerance errors and physical replay

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/physical-tolerances.md)

A [tolerance study](studies.md) can give several parameters one manufacturing error. For example, the
local X and Y decentring of a plate can share a single radial limit. Saving each normalized draw and
its signed physical offsets lets another design undergo the same disturbances.

## Try a 5 µm radial limit

Save this as `plate.json`. The example uses a built-in polarization design and two component-local
translations. Its limit is in µm, its parameters and applied offsets in mm.

```json
{
  "design": {"builder": "polarization_control"},
  "samples": 8, "seed": 17, "cohort": "development",
  "parameters": [
    {"name": "dx", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": ["$value", 0, 0]}]},
    {"name": "dy", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": [0, "$value", 0]}]}
  ],
  "physical_groups": [
    {"id": "plate-centering", "kind": "radial", "channels": {"x": ["dx"], "y": ["dy"]},
     "limit": {"value": 5, "unit": "um"}, "distribution": {"kind": "normal", "truncate_sigma": 3}}
  ]
}
```

```sh
os-optics-kit tolerance plate.json --out frozen --draw-only
os-optics-kit tolerance --verify-seed frozen
os-optics-kit tolerance plate.json --replay-samples frozen --plan-only --out replay
```

The first command saves the sample set before evaluation. The second checks the archive and regenerates
the sample bytes from the seed. The third validates and reuses the stored offsets without generating random
numbers. Inspect `replay/requests/s0001.json` or execute the plan with `os-optics-kit study run replay`.
Use `--base alternate.json` on replay to apply those offsets to another compatible nominal Project.

## Specify the physical groups

Omit distributions on individual parameters when declaring `physical_groups`. Each named parameter must
occur in exactly one channel of one group. Channels contain nonempty lists of names. Keep a common unit
within each group. Supply a nonnegative `limit` in that unit or as a quantity and an explicit
`distribution` of `{"kind":"uniform"}` or `{"kind":"normal","truncate_sigma":3}`. A capability or
drawing limit alone says nothing about probability. For normal draws the limit equals the positive
cutoff in standard deviations multiplied by σ.

| Kind | Channels | Meaning of the limit |
| --- | --- | --- |
| `shared` | `{"value":["nd_A","nd_B"]}` | Absolute bound of one signed offset. Use the same channel for a single material batch, a separate group per property and one name for an independent scalar. |
| `radial` | `{"x":["dx"],"y":["dy"]}` | Upper bound of the Euclidean norm. Uniform draws cover equal areas equally. Normal draws use an isotropic bivariate normal conditioned on the radius. |
| `surface_pv` | `{"quartic":["q"],"astig_0":["a"],"astig_45":["b"]}` | One peak-to-valley (PV) budget for the combined residual shape of a surface. |

For the surface model, let t be the square of normalized pupil radius and θ the azimuth. The residual
height is `4 q t(t−1) + t (a cos(2θ) + b sin(2θ))/2`. The sampler draws a direction uniformly on the
unit sphere of the three coefficients and scales the combined PV to the absolute value of one centered
scalar draw. The extrema use both angular envelopes over 0 ≤ t ≤ 1. The parameters must implement these
modes with the declared units in their edit templates or builder. A `binds` entry identifies a component,
surface and field. It does not synthesize an optical surface or convert a height into a radius error.

Without `physical_groups`, the independent sampler keeps its original PCG64 sequence, parameter order,
CSV layout and seed check. Grouped studies use one PCG64 stream per sampler version, cohort, seed and group
id. `cohort` defaults to `development`. Reserve `holdout` for independent checks. Extending the sample
count, reordering groups or changing a limit preserves the common dimensionless draws for the same law
and channels. Changing a limit changes the physical study. `--zero-tolerance` sets every applied limit to
zero and retains the underlying standardized draws.

### Protect the declared limits

Each bound element, surface and field can occur only once in the study. A radial or surface channel
can act on several distinct elements, once per element and surface. Use one relative transform per
rigid axis with `$value` and scale +1. Repeating a move or scaling it would make the signed offset
disagree with the actual motion. Use a separate parameter for each element in a shared channel.

Edits run in parameter order, even across groups. `set_component_pose` and `set_observation_pose`
replace each supplied vector in full. Setting `position_mm` after a sampled translation of that element
would erase the translation, even if the placeholder is on another axis. Supplying `quaternion_wxyz`
after a sampled rotation would erase the rotation. Planning and archive checks reject both cases.
A shared group can set an absolute position first. Use relative translations for the remaining axes.

Any explicit `binds` must agree with a field the kit can infer from the edit. Independent sampling
cannot isolate a `holdout` stream. Declare physical groups for that cohort.

Keep the nominal targets and compute budget fixed. Parameters, active compensators and conditions
cannot use `set_target`, `add_target`, `remove_target` or `set_compute_budget`. Custom builders must return
the same `targets` and `compute_budget` for every sample. A legacy independent study can still scan a
target threshold and reproduce it from the seed. Such a scan varies the decision rule and does not
measure yield at a fixed threshold.

## Audit what was applied

- `sampling.json` records the law, limit, unit, channels, physical bindings, sampler and NumPy versions,
  and digests of the samples, physical definitions and study inputs. The input digest includes the
  nominal Project identity and the normalized study. Hashes detect inconsistent files. They do not
  authenticate a jointly rewritten archive.
- `samples.csv` records `standard` (dimensionless fractions), `amplitudes` (absolute scalar, vector
  length or PV), individual signed offsets, applied values, units and per-sample hashes. The same
  `physical_sha256` appears in the request labels and the finished sample record.
- Use separate source and output directories. Replay requires identical cohort, seed, count, group ids,
  channels, units, distributions, limits, zero-tolerance mode and the same local edits in the same order. The same local
  error can follow a component that moved between nominal designs. A change of the external frame of a
  mapped move changes its identity. Review nominal poses, optional surface coordinates and any unbound
  parameters when interpreting cross-design results. A builder supplies its own physical interpretation.

```python
from os_optics_kit import tolerance_study as ts

a = ts.read_physical_samples("frozen")
b = ts.read_physical_samples("replay")
comparison = ts.compare_physical_samples(a, b)
assert comparison["pairable"]
print(comparison["different_coordinates"], comparison["same_input"])
```

The reader checks the archive without NumPy or the Engine. The comparison lists common and unmatched
groups, changed limits, changed definitions, differing standard variates and mismatched sample ids.
`all_z_exact` only covers common groups and ids. `pairable` requires matching physical identities and
the same sampler, NumPy version and cohort. It says nothing about whether two studies evaluated the
same targets, operating conditions or compensators.
