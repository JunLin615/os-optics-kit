# dfx profile: edit the limits

A capability profile (`os-optics-kit.dfx-profile`, version 1) holds sources, processes, test methods, rules and
limit rows. `--profile` takes a complete BASE (bundled name, JSON or table directory); `--overlay` an OVERLAY layered
on it (repeatable, later ones win): each overlay entry replaces the base's entry of the same id whole, new ids are
appended. The result is validated.

## Edit as tables

```sh
os-optics-kit dfx profile export --out my-profile
os-optics-kit dfx profile validate my-profile
os-optics-kit dfx profile import my-profile --out mine.json
```

- Files: `profile.csv` (`field,value`), `sources.csv`, `processes.csv`, `methods.csv`, `method_specs.csv`,
  `method_configurations.csv`, `rules.csv`, `limits.csv`; UTF-8 with BOM, `|` separates list items, an empty cell
  is absent. `PROFILE.md` is never read. Unknown files or columns are refused.
- An edited export is a BASE (`--profile my-profile`). Set its `status` and the changed rows' `basis` to
  `USER_DEFINED` or `SUPPLIER_STATED` (`PUBLIC_STATUS_MISMATCH` otherwise).
- An overlay directory: `profile.csv` with `kind` `OVERLAY`, its own `profile_id`, `profile_version` and `status`,
  plus only the tables it changes.

## Limit rows

- Columns: `limit_id`, `rule_id`, scope (`process`, `surface_shape`, `surface_form`, `domain`, `material`,
  `characteristic`, `element_shape`, `form_definition`, `coating_kind` as `A|B`; `outline_diameter_mm`, `clear_diameter_mm`,
  `test_diameter_mm`, `slope_window_mm` as intervals `[a,b)`, an open end empty: `[25,)`, one value `[1,1]`),
  `value`, `unit`, `policy`, `basis`, `source_refs`, `assumption`, `note`. An empty scope cell constrains nothing.
- A row that is not DISABLED states its metric's `defining_scope` (`dfx metrics`), or the profile is refused:
  `slope_window_mm` as one window `[w,w]` (windows do not scale), `form_definition` `IRREGULARITY` (power removed)
  and/or `TOTAL`. A request of another definition, or none, finds no limit (NOT_EVALUATED).
- Bundled `SCR.*` rows: `element_shape` ROUND; form rows `domain` CLEAR.
- The most specific row whose scope the measurement meets applies; none: `NO_LIMIT_IN_SCOPE`. One as specific
  needing an attribute the measurement lacks: `SCOPE_ATTRIBUTE_UNKNOWN`. Equal overlaps are refused.
- `policy`: `HARD` (a miss is FAIL), `ADVISORY`, `MANUAL` (MANUAL_REVIEW), `DISABLED` (no row; listed in coverage).
- A row that is not DISABLED states value, unit and a declared source; a `DERIVED_SCREENING` row its `assumption`.

## Test methods

- `method_configurations.csv`: one row per real setup (e.g. one transmission sphere); its `envelope_*` replace the
  method's, `envelope_requires` merges. FEASIBLE needs one setup passing every predicate.
- `envelope_min_r_number` / `_max_r_number`: the band of |R| / D a setup covers (a plane fails a maximum).
- A departure limit states `envelope_departure_reference`: `VERTEX_AND_RIM`, `MINIMAX_SPHERE` or `UNSTATED`.

## Test uncertainty

`methods.csv` `expanded_uncertainty_value`, `_unit`, `_k`, `_basis` (`USER_QUALIFIED`, `CALIBRATION_REPORT`,
`SUPPLIER_STATED`), `_source_refs` give the U of `T/(2U)`; `_applies_to` (`surface_shape=CONIC;test_diameter_mm=[0,40]`)
and/or `_subjects` (`A1|A2/S1`) say where it applies (neither: no number;
excluding nothing: `profile validate` warns). `_conditions` is a note. Published accuracy or noise figures go to `method_specs.csv`, never U.

## Refusals

`PROFILE_INVALID` and `TABLE_INVALID` (exit 4, nothing written) list each problem's `code`, `path` and, for
tables, `file`, `row`, `column`.
