# export: tolerance-report

Read this page to turn a finished `tolerance` study, and optionally a `sensitivity` study of the same base Project,
into a tolerance budget. It reads study files only; no Engine is needed.

## Command

```
os-optics-kit export tolerance-report [PROJECT] --tolerance TOL_DIR [--sensitivity SENS_DIR] [--share S] --out DIR
```

`PROJECT` defaults to the study's `samples/s0000/project.json`. A given Project must be the study's base Project
(`PROJECT_MISMATCH`).

Add `--pieces` for verified grouped samples, actual offsets, commands and field readings. See
`tools/export/pieces.md` for holdouts and matching external trials. Locked-focus summaries keep optical,
mechanical, policy and joint counts separate. Unknown decisions suppress the corresponding Wilson interval.

## Bindings

A parameter or compensator may state `"binds": {"element", "surface", "field"}` in its spec. Otherwise the kit infers
it from the ops when they are unambiguous:

- `set_optical_model_value` with `/surfaces/1/radius_mm`: surface 2 of the one component using the model, field `R`; for
  the model of a compound unit's member (a lens record) the element is `UNIT/MEMBER`;
- `transform` of one element: `axial`, `decentre_x`, `decentre_y` for a translation along one of its own axes, or
  `tilt_x`, `tilt_y`, `roll` for a rotation about one through its origin; `transform_member` gives the same for
  `UNIT/MEMBER`;
- `set_source_model`: the source and the changed field.

Anything else is `PARAM_UNBOUND`, with the reason.

## Quantities, per selected target

- tolerance `T` = max(|low|, |high|) of the distribution's offset bounds;
- sensitivity `S`: the sensitivity study's derivative, never estimated;
- contribution `|S x T|`, plus `|C| T² / 2` with the second difference `C` when the pair is flagged `NEAR_EXTREMUM` (a
  decentre or tilt of a centred lens), RSS total, and share contribution² / sum of contribution²;
- margin `B`: the distance from nominal to the nearest target bound. Only an EXACT nominal value (the exact value
  rule on `samples/s0000/sample.json`) has one; `nominal_value_kind` names any other kind;
- inverse tolerance `sqrt(share) x B / |S|` (or the `T` that solves the second-order form), the tolerance that uses
  `share` of `B²` (default 1/N).

The budget is uncompensated: with compensation, compare it with the as-built yield (`budget_note` says so).

Without a margin, RSS / margin and the inverse tolerances are null. A derivative of non-exact values (sensitivity
`value_use: reported`) gives no contribution.

Monte Carlo yield is PASS/n, as built and compensated, with a Wilson 95 % interval (z = 1.959963984540054). The
compensators section gives each compensator's bounds and the offsets it took. A missing quantity is null, with its
reason.

## Loss log

`loss-log.json` uses the `export zmx` schema. The entries are:

- `PARAM_BOUND` (EXACT);
- `PARAM_UNBOUND`, `TOLERANCE_NOT_SIMULATED` (DEGRADED). The second covers surface form, homogeneity, and index or
  Abbe grade, plus every radius, vertex, decentre, tilt and axial position the study did not perturb;
- `SENSITIVITY_UNAVAILABLE`, `SENSITIVITY_NOT_EXACT`, `SENSITIVITY_FLAGGED`, `SENSITIVITY_NOMINAL_DIFFERS`,
  `NOMINAL_NOT_EXACT`, `MARGIN_UNAVAILABLE`, `YIELD_SAMPLES_NOT_EVALUABLE`, `COMPENSATION_INCOMPLETE` (DEGRADED);
- `SENSITIVITY_STUDY_MISMATCH`, `SENSITIVITY_PARAMETER_DIFFERS`, `SENSITIVITY_UNIT_MISMATCH`,
  `ZERO_TOLERANCE_STUDY` (REFUSED).

## Exit codes

- 0 `EXPORTED`.
- 1 `REFUSED`: the three files are still written, and the refused quantities are null.
- 4: invalid input, and nothing is written. The codes are `STUDY_INVALID` (also yield counts that are not integers
  with 0 <= numerator <= denominator), `BINDS_INVALID`, `PROJECT_MISMATCH` and `OUTPUT_EXISTS`; an unaggregated
  study gives `STUDY_NOT_AGGREGATED`.
