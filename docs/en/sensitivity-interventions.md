# Diagnosing joint failures with saved tolerance samples

[Studies](studies.md) · English · [简体中文](../zh-CN/sensitivity-interventions.md)

Use `sensitivity --intervene` to answer two questions on the same parts. Would removing a group of errors help
with the original focus commands? How many parts would an independent refocus recover or lose?

## Reproduce a comparison

In a checkout, save the following as `groups.json`. It uses the public expansion and focus example.

```json
{
  "groups": {
    "control": [],
    "axial": ["L2_axial"],
    "waist": ["source_waist_radius"],
    "both": ["L2_axial", "source_waist_radius"]
  },
  "command_steps": {"refocus": {"value": 10, "unit": "um"}},
  "command_bias": {"refocus": {"value": -1, "unit": "um"}}
}
```

```sh
os-optics-kit tolerance cases/expansion-focus/studies/tolerance_expander_refocus.json --out tol --no-plots --no-report
os-optics-kit sensitivity groups.json --intervene tol --out diagnosis
os-optics-kit study aggregate diagnosis
```

The Python entry is `os_optics_kit.study.interventions.run_interventions(spec, source, study_dir)`.
Use a development tolerance study planned with edit operations. A Python build callback alone cannot be replayed
from its name. Keep both the input and any local sensitivity study separate from the output, including when using
`--overwrite`. A study tagged `"cohort": "holdout"` cannot supply these diagnostics.

For independent draws, list parameter names. With physical groups, list whole group IDs. For instance, removing
a radial decenter resets both channels and every parameter bound to them. The remaining offsets, parameter units,
edit order, targets, evaluator mode, Engine build and catalog stay fixed. The source is read-only. The control
replays the same errors and allows a direct reproducibility check.

Planning checks the source records against the saved requests and plan. Aggregation repeats these checks on
the intervention records without needing the source directory. For physical groups and per-condition focus,
readings copied from another sample or a missing result binding stop the comparison with `STUDY_UNVERIFIED`.
Resume the affected study to re-evaluate those samples. A draw that has no record stays `UNKNOWN` in a
partially executed study.

## Read the paired results

One request represents one intervention on one saved draw. The unchanged nominal is a separate request outside
the counts. `max_evaluations` caps these requests, including nominal. The additional Engine calls for compensation
and held commands enter `budget.runs_max` in `study.json`. Use `--plan-only` followed by `study run diagnosis`,
or `--resume` after interruption. Aggregation reads the saved baseline and retraces without solving or sampling.

| Stage or contrast | Comparison |
| --- | --- |
| `as_built` | Without compensation, compare the intervened part with its original as-built result. |
| `held` | Apply the original part's solved offsets or per-condition focus commands to the changed part. |
| `recompensated` | Start a fresh bounded solve on the changed part using the original objective. |
| `adjusted` | Quantize the original command on a zero-based grid, then add bias. |
| `feedback` | Compare held to recompensated to isolate the effect of re-solving. |
| `command_effect` | Compare held to adjusted to measure the simulated effect of the command changes. |

With compensation, compare each stage to the original compensated result. Use `command_steps` and
`command_bias` by compensator name in its offset unit or by condition name in mm for absolute focus commands.
Quantities can specify compatible units. Steps must be positive. Round nearest with ties to even. Unlisted
commands stay unchanged. Only the explicit adjusted diagnostic can leave a discrete candidate grid, and
travel bounds still apply. The `adjusted:off_grid` column lists these conditions.
Missing or out-of-range commands never default to zero. A failed solve leaves the
comparison unresolved, even when the as-built part passed.

Inspect `table.csv` by `source_id` and group. The request ID points to the full record in `samples/<id>/sample.json`.
In `summary.json`, inspect `groups.<name>.contrasts` for each paired four-cell table. Only definite failures
that become passes count as gains. The converse counts as a loss. Unresolved pairs stay in the denominator
and appear in `unknown_ids` (exit 2). `net_gain` subtracts losses from gains across definite pairs.
`losses_vs_subset` names parts that passed after a smaller reset and failed after adding more resets.

The `failed` and `unresolved` lists identify each component by condition and target. The condition is null for a
single Project. For an assembly or policy check the target is null and `check` names its type. `overlap` counts co-failures by component and
names the affected parts. A sole failure is exclusive only when all other components are decided. `worst`
reports the smallest signed acceptance margin per metric and unit among known components. The `worst_changes` columns show the field before and after each reset and the change in margin. A negative margin
means a violation. At zero, follow the declared comparison operator. Missing evidence cannot earn a pass.

## Check a local approximation

Optionally add `"local_sensitivity": "local"` to `groups.json` to use an existing finite-difference study
relative to the spec file. Use the same nominal Project, evaluator, units, parameter names and edit operations.
For each shared target, `local_check` predicts the change by multiplying each nominal derivative by the negative
of its saved offset and summing across the reset parameters. Compare it with the retraced as-built change.
The residual is retraced minus predicted in the target unit. `opposite_sign_ids` identifies contradictions.
A missing derivative or unusable target leaves the corresponding comparison empty.

These are simulated counterfactuals. A full reset can remove a cancellation, and the joint result need not
equal the sum of the individual gains. Review the actual losses and unresolved IDs before making any decision.
No design parameters, production tolerances or optimization objectives are changed.
