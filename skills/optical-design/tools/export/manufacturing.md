# export manufacturing: the lens parameter table

`os-optics-kit export manufacturing P.json --out DIR [--configuration ID] [--spec SPEC.json] [--requirements
REQ.json] [--tolerance TOL_DIR [--sensitivity SENS_DIR]] [--xlsx] [--overwrite]` writes one row per glass element of a
coaxial Project, in sequence. Not requested: offer it.

## Inputs

- The Project, coaxial as for `export zmx`; `--configuration ID` when it has several.
- `--spec`: the lens spec of `cad export` (`tools/cad/export.md`): part numbers, tolerances, ISO 10110 `0/`-`6/`,
  coatings, chamfers.
- `--requirements`: the requirements file of `dfx check` (`tools/dfx.md`): tolerances, form PV/RMS, slope error,
  chamfer. A field it states replaces the spec's.
- `--tolerance`, `--sensitivity`: finished studies of this Project (`tools/export/tolerance-report.md`).

## Outputs

- `DIR/manufacturing.json`: per element its id (`L1`; `L2:G1` for a glass of cemented component `L2`), its `part_id`
  (as in `cad export`), glass (id, name, provenance, n_d, V_d), centre and edge thickness, outline diameter, tolerances, `4/`, and per surface the
  radius (ISO text `R CX`/`CC`/`PL`), conic, asphere, clear and mechanical diameter, sags, form, slope error, `5/`, `6/`,
  roughness, coating, chamfer. Aperture plates apart.
- Every field is `{value, unit, iso10110, source}`. `source` names the surface table entry
  (`surface_table:...`), the kit's part or the input entry (`spec:defaults.centering`). Table
  numbers are exact decimal texts; edge thickness and sags hold to 1e-6 mm.
- An ISO 10110 text also has `reading`: `terms` in fixed units (form in nm with `reference_wavelength_nm`), or a
  `message` why it is not read (`INDICATION_NOT_READ` in the loss log). CSV: `*_converted`; workbook: `Indications`.
- A field no input states is `null` and in `missing`; `missing_required`: those a production drawing needs.
- n_d needs the d line and V_d the d, F and C lines inside the glass's declared `valid_band_nm`; else the field is
  `null` and `SPEC_FIELD_MISSING` names the lines outside. A `CONSTANT_INDEX` glass has no V_d.
- `DIR/manufacturing.csv` (a row per element, `front_*`/`back_*` columns) and `DIR/manufacturing.md`.
- With `--tolerance`: per element `tolerances` (its sampled offsets, contribution and RSS share per target) and
  `not_simulated`; `other_tolerances` belong to no element. Also `DIR/manufacturing-tolerances.csv`.
- With `--xlsx`, `DIR/manufacturing.xlsx`.
- `DIR/loss-log.json`: the `export zmx` loss log shape with `export: "manufacturing"`. Kit entries
  (`source: "kit"`): `SPEC_FIELD_MISSING` (one per element and field), `INDICATION_NOT_READ`,
  `COATING_PERFORMANCE_ONLY`, `DIFFRACTIVE_BASE_SURFACE` (sags without the relief).

## Exit codes

- 0 `EXPORTED`.
- 1 `REFUSED`: only `DIR/loss-log.json` is written, never a table without an element. For a system off the +Z
  axis (`NON_COAXIAL_POSE`) or a lens record (`COMPOUND_UNSUPPORTED`; `cad export` takes both), a mirror
  (`REFLECTION_UNSUPPORTED`) or an unbuildable lens.
- 1 `REFUSED` with all files written: a sensitivity study that does not fit (`SENSITIVITY_STUDY_MISMATCH`, ...; its
  quantities null), or a tolerance study of zero offsets (`ZERO_TOLERANCE_STUDY`).
- 4: input error: `PROJECT_INVALID`, `CONFIGURATION_REQUIRED`/`CONFIGURATION_UNKNOWN` (loss log kept),
  `PROJECT_MISMATCH` (a study of another Project), `SPEC_INVALID`, `SPEC_PART_UNKNOWN`, `REQUIREMENTS_INVALID`,
  `OUTPUT_EXISTS`.

## Limits

Rows are keyed by component id: renumbering renames rows; `part_id` stays. A reading claims no conformity with
ISO 10110. No PDF.
