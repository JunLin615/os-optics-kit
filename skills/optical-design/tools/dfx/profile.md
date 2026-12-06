# dfx profile: edit the limits

A capability profile (`os-optics-kit.dfx-profile`, version 1) holds sources, processes, test methods, rules and
limit rows. `--profile` takes a complete BASE (bundled name, JSON or table directory); `--overlay` an OVERLAY layered
on it (repeatable, later ones win): each overlay entry replaces the base's entry of the same id whole, new ids are
appended. The merged profile is validated.

## Edit as tables

```sh
os-optics-kit dfx profile export --out my-profile
os-optics-kit dfx profile validate my-profile
os-optics-kit dfx profile import my-profile --out mine.json
```

- Files: `profile.csv` (`field,value`), `sources.csv`, `processes.csv`, `methods.csv`, `method_specs.csv`,
  `method_configurations.csv`, `rules.csv`, `limits.csv`; UTF-8 with BOM, `|` separates list items, an empty cell
  is absent. `PROFILE.md` is a view, never read. Unknown files or columns are refused.
- An edited export is a BASE: `--profile my-profile` (or the imported JSON). Set `status` in `profile.csv` and the
  changed rows' `basis` to `USER_DEFINED` or `SUPPLIER_STATED`: a `PUBLIC_SCREENING` layer holds neither
  (`PUBLIC_STATUS_MISMATCH`).
- An overlay directory: `profile.csv` with `kind` `OVERLAY`, its own `profile_id`, `profile_version` and `status`,
  plus only the tables it changes (header row and the changed or new rows).

## Limit rows

- Columns: `limit_id`, `rule_id`, scope (`process`, `surface_shape`, `surface_form`, `domain`, `material`,
  `characteristic`, `element_shape`, `form_definition` as `A|B`; `outline_diameter_mm`, `clear_diameter_mm`,
  `test_diameter_mm`, `slope_window_mm` as intervals `[a,b)`, an open end empty: `[25,)`, one value `[1,1]`),
  `value`, `unit`, `policy`, `basis`, `source_refs`, `assumption`, `note`. An empty scope cell constrains nothing.
- Defining scope (`dfx metrics`: `defining_scope`): a row that is not DISABLED states it, or the profile is refused
  (exit 4, the row's path). `slope_window_mm`: the one window a slope-error limit holds for, as `[w,w]`
  (`DEFINITION_NOT_STATED` without it, `DEFINITION_NOT_SINGLE` for a range); windows cannot be scaled to each other.
  `form_definition`: what a form-PV limit covers, `IRREGULARITY` (power removed), `TOTAL` or both. A request over
  another window or definition, or stating none, finds no limit (NOT_EVALUATED). Add a row for the one you need,
  from a source that states it.
- The bundled `SCR.*` rows are scoped `element_shape` ROUND (round-lens sources) and the form rows `domain` CLEAR (a
  test domain larger than the clear aperture finds no limit).
- The most specific row whose scope the measurement meets applies; none: NOT_EVALUATED `NO_LIMIT_IN_SCOPE`. A row
  at least as specific that needs an attribute the measurement lacks: NOT_EVALUATED `SCOPE_ATTRIBUTE_UNKNOWN`.
  Overlapping rows equally specific are refused (`AMBIGUOUS_OVERLAP`).
- `policy`: `HARD` (a miss is FAIL), `ADVISORY` (ADVISORY), `MANUAL` (MANUAL_REVIEW), `DISABLED` (no row; the
  rule's coverage lists the subject).
- A row that is not DISABLED states its value and unit and cites a source declared in `sources.csv` (or the base);
  a `DERIVED_SCREENING` row states its `assumption`.

## Test methods

- `method_configurations.csv`: one row per real setup of a method (e.g. one transmission sphere); its `envelope_*`
  replace the method's, except `envelope_requires`, which is merged (the union). FEASIBLE needs one setup passing
  every predicate; of several, the report names the largest `envelope_min_r_number`.
- `envelope_min_r_number` / `envelope_max_r_number`: the R-number band |R| / D a setup covers (a plane has none
  and fails a maximum). A lower bound above the upper bound is refused.
- A departure limit states `envelope_departure_reference`: `VERTEX_AND_RIM`, `MINIMAX_SPHERE` (above the limit:
  UNKNOWN) or `UNSTATED` (UNKNOWN).

## Test uncertainty

`methods.csv` `expanded_uncertainty_value`, `_unit`, `_k`, `_basis` (`USER_QUALIFIED`, `CALIBRATION_REPORT`,
`SUPPLIER_STATED`), `_source_refs` give the U of `T/(2U)`; `_applies_to` (`surface_shape=CONIC;test_diameter_mm=[0,40]`)
and/or `_subjects` (`A1|A2/S1`) say where it applies (neither: never a number, `UNCERTAINTY_UNBOUND`). `_conditions` is a note, never evaluated.
Published accuracy or noise figures go to `method_specs.csv` and are never used as U.

## Refusals

`PROFILE_INVALID` and `TABLE_INVALID` (exit 4, nothing written) list every problem with `code`, `path` and, for
tables, `file`, `row` and `column`.
