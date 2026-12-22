# Grouped sensitivity on saved samples

Use a development tolerance study with explicit parameter edits. Keep holdout samples separate. See
`tools/tolerance/compensation.md` for the compensator objective and bounds.

```json
{
  "groups": {"control": [], "axial": ["L2_axial"], "both": ["L2_axial", "source_waist_radius"]},
  "command_steps": {"refocus": {"value": 10, "unit": "um"}}
}
```

```sh
os-optics-kit sensitivity groups.json --intervene tol --out diagnosis
```

Each entry in `groups` names a separate intervention. Use parameter names for independent draws or whole
physical group IDs for grouped draws. The command resets the listed offsets to zero, keeps every other saved
offset, and retraces each modified sample. An empty list retraces the unchanged control. Use a separate output
directory. The source fixes the Project, target list, Engine, catalog and evaluator.

- With compensation, `held` replays the original sample's command and `recompensated` solves again. For multiple
  conditions each held focus belongs to one condition. A missing command stays unresolved.
- Optional `command_steps` and `command_bias` create a separate `adjusted` stage. Round to the nearest step
  (ties to even), then apply bias. Supply compensator offsets in their units or per-condition commands in mm.
- Without compensation, compare the `as_built` stage only.
- Optional `local_sensitivity` names a compatible sensitivity study directory relative to the spec. Read
  `local_check` for the nominal first-order prediction and the actual change in the as-built target.

`table.csv` records one intervention per source ID. `summary.json` gives the source baseline, worst margins,
overlapping failures and paired counts. Inspect `loss_ids`, `unknown_ids`, `losses_vs_subset` and
`opposite_sign_ids` before acting on any gain. `feedback` compares the held result to the re-solved one.
`command_effect` compares the held result to the adjusted one. Exit 2 flags unresolved pairs.
Resetting errors tests a counterfactual. These gains cannot predict production yield or prescribe an adjustment.
