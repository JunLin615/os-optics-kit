# Focus and acceptance by condition

[Studies](studies.md) · English · [简体中文](../zh-CN/locked-focus.md)

A tolerance sample represents one built unit. To choose focus at several object distances without changing that
unit's errors, declare `compensation.conditions` and `components`. This mode uses one relative translation in mm
with nominal zero. The ordinary `compensation.objective` mode remains available separately.
`--no-compensation` runs the as-built samples alone.

## Two source positions

Save the example as `lock.json`. The expander's source starts at design X = −100 mm. The second condition moves
it to −200 mm before applying the focus command. Both conditions start from the same perturbed Project.

```json
{
  "design": {"builder": "expander_focus", "arguments": {}},
  "samples": 1, "seed": 19, "max_evaluations": 2,
  "parameters": [{
    "name": "spacing", "unit": "mm",
    "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
             "translation_mm": ["$value", 0, 0]}],
    "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}
  }],
  "compensation": {
    "compensators": [{
      "name": "refocus", "nominal": 0, "unit": "mm", "bounds": [-1, 1],
      "ops": [{"op": "transform", "selector": {"ids": ["focus"]},
               "translation_mm": ["$value", 0, 0]}]
    }],
    "conditions": [
      {"name": "near", "distance_mm": 100},
      {"name": "far", "distance_mm": 200, "nominal_focus_mm": 0.1,
       "ops": [{"op": "transform", "selector": {"ids": ["SRC"]},
                "translation_mm": [-100, 0, 0]}]}
    ],
    "focus_offsets_mm": [-0.1, 0, 0.1],
    "components": [
      {"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.1},
      {"target": "expanded_radius", "use": "acceptance", "operator": ">", "threshold": 0},
      {"target": "waist_location", "use": "diagnostic"}
    ]
  }
}
```

```bash
os-optics-kit tolerance lock.json --out units --evaluator session --no-plots --no-report
os-optics-kit study aggregate units
```

`distance_mm` records the positive object distance. Supply the native `edit` operations in `ops` that establish
the condition in your own coordinate system. Allowed edits are `transform`, `set_source_model`,
`set_component_pose` and `set_observation_pose`. The planner rejects two distinct distances with identical edited
Projects and condition edits that erase sampled perturbations. A condition name identifies a station.

The command is the decimal sum of `nominal_focus_mm` (default zero) and a bounded offset. For example,
0.1 mm + 0.2 mm reaches the closed 0.3 mm travel limit exactly. On a discrete actuator, list the
allowed offsets in `focus_offsets_mm`. The first maximum wins. If the Engine refuses an individual pose for
invalid optical solids, its offset stays in the trace as infeasible and the remaining offsets are tested.
Cancellation or an execution error stops the solve. Without a list the existing bounded search runs
at each condition, with the usual convergence and bound checks. An unsuccessful solve leaves the command missing.
For each sample allow one as-built run plus one trial per offset (or at most `compensation.max_evaluations`
continuous trials) and one locked measurement **per condition**. The condition probes run in an in-memory Engine
session. The selected evaluator still controls the ordinary nominal and as-built records.

## Pick the active readings

Each named component has a single role.

| `use` | Selects the command | Required for optical acceptance |
| --- | --- | --- |
| `focus` | yes | yes |
| `acceptance` | no | yes |
| `diagnostic` | no | no |

Use `>`, `>=`, `<` or `<=` and a threshold in the target's unit. The signed margin is the value minus a lower
limit or an upper limit minus the value. The solver maximizes the smallest focus margin divided by its positive
`scale` (default 1 in that unit). Only exact readings enter the solve and grading. A zero margin violates a
strict limit. A qualified measurement retains its value and kind for inspection.

A detector SNR lower bound can satisfy the project's minimum and still leave a separate upper limit
`UNKNOWN`. The study keeps the target's `value_basis` and `validity` when present. A bound on the same
plane's power alone leaves an exact geometric reading usable. Older samples without those fields
still use their recorded states and codes. Read the original run to recover any omitted qualifications.

To read a spectral line, use a unique component name and the [MTF](mtf.md) selector. For example, the
[achromatic imaging Project](../../cases/achromatic-imaging) supports this component.

```json
{"target": "axis-d-t", "use": "focus", "azimuth_deg": 0,
 "operator": ">", "threshold": 0.5,
 "mtf": {"observation": "image", "source_id": "SRC", "wavelength_nm": 587.5618,
         "frequency_cyc_per_mm": 20, "direction": "tangential"}}
```

Choose `tangential` or `sagittal`. The source and wavelength select one curve, in cycles/mm.
`field` and `azimuth_deg` label existing rays. Configure the sources in the Project to represent those fields.
For eight azimuths, put both directions at each principal azimuth in `focus` and both directions at each diagonal
in `acceptance`. Extra edge samples can be diagnostic. Set sampling with `compensation.imaging` (for example
`launch_grid`, `psf_samples` and `psf_half_width_um`). Components supply fields and frequencies. Missing,
ambiguous or out-of-model curves cannot establish a pass. These are per-line results.

When `system_aperture.object_conjugate` is `FINITE` and a Gaussian source has zero waist offset, the imaging
grid launches parallel rays. As in [field points](field-points.md), that source's MTF is unavailable
(`FINITE_PUPIL_REQUIRED`). A required reading in this state cannot select focus or certify a pass.
Other sources retain their own measurement status.

## Joint decisions

Add `compensation.assembly` to request the [assembly check](dfx.md) at each **actual** command. Its nominal
Project hash must match. Use a single transform of exactly the `moving` IDs along design +Z. Condition edits
must leave each moving component at its as-built pose. Put its nominal travel in `nominal_focus_mm`.
A source may move to set the object distance. The independent full-travel limits remain separate. An optional inline `compensation.constraint_policy` checks the focused
Project. Only active acceptance rules enter the joint decision.

`summary.json` and stdout record optical, mechanical, policy and joint counts in
`compensation.joint_acceptance`. A disabled check is null. With neither assembly nor acceptance policy,
use the optical result. A definite failure wins over missing evidence. Otherwise a missing command, sample,
required reading or check yields `UNKNOWN`. A partial measurement can establish a failure but cannot certify
a pass. Every requested unit remains in the denominator. Top-level counts,
status and the exit code still describe the as-built study.

The `focus:<name>:mm` and `condition:<name>:*` columns describe each condition. `joint:outcome` applies once
per sample.

Each locked-focus unit, including an independent draw, stores an execution-time `result_binding_sha256` covering
the request, readings and commands. Aggregation checks this binding before writing. A missing or changed binding
raises `STUDY_UNVERIFIED`. Run `os-optics-kit study run units --resume` to re-evaluate affected units and complete
any missing ones. Both evaluators reuse intact results. A regular report flags unbound older units as `MISSING`.
Earlier nominal records retain their original Project and input identity checks.

To inspect components and margins from saved records alone, verify the record before grading its conditions.

```python
from os_optics_kit.study import aggregate, result_binding, store

plan = store.read_study("units")["normalized"]["compensation"]
request = store.read_request("units", "s0001")
record = store.read_record("units", "s0001")
result_binding.verify_record(request, record, store.sample_dir("units", "s0001"))
unit = aggregate.joint_acceptance(record, plan)
for condition in unit["conditions"]:
    print(condition["name"], condition["focus_mm"], condition["optical"])
```

The join checks the request hash, sample ID, physical sample digest when present, plan, condition and focus lock.
For a separate experiment, `study.locked_focus.evaluate` accepts `fixed_focus_mm` keyed by condition name.
Missing keys never trigger refocusing. Off-grid commands are available only for diagnostics, with
`allow_off_grid=True` explicitly set on both evaluation and reduction. Bounds still apply.
