# export manufacturing: the lens parameter table

`os-optics-kit export manufacturing P.json --out DIR [--configuration ID] [--spec SPEC.json] [--requirements
REQ.json] [--tolerance TOL_DIR [--sensitivity SENS_DIR]] [--xlsx] [--overwrite]` writes one row per glass element of a
coaxial Project, in sequence. Not requested: offer it (`workflows/delivery-depth.md`).

## Inputs

- The Project, coaxial as for `export zmx`; `--configuration ID` when it has several.
- `--spec`: the lens spec of `cad export` (`tools/cad/export.md`): part numbers, tolerances, ISO 10110 `0/`-`6/`,
  coatings, chamfers.
- `--requirements`: the requirements file of `dfx check` (`tools/dfx.md`): tolerances, form PV/RMS, slope error,
  chamfer. A field it states replaces the spec's.
- `--tolerance`, `--sensitivity`: finished studies of this Project (`tools/export/tolerance-report.md`).

## Outputs

- `DIR/manufacturing.json`: per element its id (`L1`; `L2:G1` for a glass of cemented component `L2`), glass (id, name,
  catalog provenance, n_d, V_d), centre and edge thickness, outline diameter, tolerances, `4/`, and per surface the
  radius (ISO text `R CX`/`CC`/`PL`), conic, asphere, clear and mechanical diameter, sags, form, slope error, `5/`, `6/`,
  roughness, coating, chamfer. Aperture plates apart.
- Every field is `{value, unit, iso10110, source}`. `source` is the surface table entry
  (`surface_table:surfaces[2].radius_mm`), the kit's part (`lens_part:edge_thickness`), or the input entry
  (`spec:defaults.centering`, `requirements:parts.L2.surfaces.S1.form`). Table numbers are exact decimal
  texts; edge thickness and sags hold to 1e-6 mm.
- A field no input states is `null` and is listed in `missing`; `missing_required` holds those a production drawing
  needs.
- n_d needs the d line and V_d the d, F and C lines inside the glass's declared `valid_band_nm`; else the field is
  `null` and `SPEC_FIELD_MISSING` names the lines outside. A `CONSTANT_INDEX` glass has no V_d.
- `DIR/manufacturing.csv` (a row per element, `front_*`/`back_*` columns) and `DIR/manufacturing.md` (summary,
  one table per element with sources, missing fields).
- With `--tolerance`: per element `tolerances` (the parameters that perturb it, their sampled offsets, contribution and
  RSS share per target) and `not_simulated`; `other_tolerances` belong to no element. Also
  `DIR/manufacturing-tolerances.csv`. Drawing tolerances come from `--spec`.
- With `--xlsx`, `DIR/manufacturing.xlsx`: tables and loss log as sheets.
- `DIR/loss-log.json`: the `export zmx` loss log shape with `export: "manufacturing"`. It holds the Engine's table
  entries (`source: "engine"`) and the kit's (`source: "kit"`): `SPEC_FIELD_MISSING` (DEGRADED, one per element and
  field) and `COATING_PERFORMANCE_ONLY`.

## Exit codes

- 0 `EXPORTED`.
- 1 `REFUSED`: only `DIR/loss-log.json` is written, never a table without an element. For a system off the +Z
  axis (`NON_COAXIAL_POSE`), a lens record (`COMPOUND_UNSUPPORTED`; `cad export` takes both) or an unbuildable lens.
  `refused.details` on stdout gives the reason of each `refused.shown` entry.
- 1 `REFUSED` with all files written: a sensitivity study that does not fit (`SENSITIVITY_STUDY_MISMATCH`, ...; its
  quantities null), or a tolerance study of zero offsets (`ZERO_TOLERANCE_STUDY`).
- 4: input error: `PROJECT_INVALID`, `CONFIGURATION_REQUIRED`/`CONFIGURATION_UNKNOWN` (loss log kept),
  `PROJECT_MISMATCH` (a study of another Project), `SPEC_INVALID`, `SPEC_PART_UNKNOWN`, `REQUIREMENTS_INVALID`,
  `OUTPUT_EXISTS`.

## Limits

Rows are keyed by component id: renumbering renames rows. ISO 10110 texts are carried, not
interpreted. No PDF.
