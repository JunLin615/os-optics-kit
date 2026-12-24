# export manufacturing: the lens parameter table

`os-optics-kit export manufacturing P.json --out DIR [--configuration ID] [--spec SPEC.json] [--requirements
REQ.json] [--overwrite]` writes one row per glass element of a coaxial Project, in sequence. It needs the Engine's
`os_optics.prescription.extract_surface_table`; without it the error is `ENGINE_FEATURE_UNAVAILABLE`.

## Inputs

- The Project, coaxial as for `export zmx`; `--configuration ID` when it has several.
- `--spec`: the lens spec of `cad export` (`tools/cad/export.md`): part numbers, tolerances, ISO 10110 `0/`-`6/`,
  coatings, chamfers.
- `--requirements`: the requirements file of `dfx check` (`tools/dfx.md`): tolerances, form PV/RMS, slope error,
  chamfer. A field it states replaces the spec's.

## Outputs

- `DIR/manufacturing.json`: per element its id (`L1`; `L2:G1` for a glass of cemented component `L2`), glass (id, name,
  catalog provenance, n_d, V_d), centre and edge thickness, outline diameter, tolerances, `4/`, and per surface the
  radius (ISO text `R CX`/`CC`/`PL`), conic, asphere, clear and mechanical diameter, sags at the clear aperture and
  the outline, form, slope error, `5/`, `6/`, roughness, coating, chamfer. Aperture plates are listed apart.
- Every field is `{value, unit, iso10110, source}`. `source` is the surface table entry
  (`surface_table:surfaces[2].radius_mm`), the kit's part (`lens_part:edge_thickness`), or the input entry
  (`spec:defaults.centering`, `requirements:parts.L2.surfaces.S1.form`). Table numbers are its exact decimal texts;
  edge thickness and sags are computed to 1e-6 mm.
- A field no input states is `null` and is listed in `missing`; `missing_required` holds those a production drawing
  needs.
- n_d needs the d line and V_d the d, F and C lines inside the glass's declared `valid_band_nm` (vacuum nm; the lines
  are the table's air lines in vacuum). Otherwise the field is `null`: a table value beyond the band is an
  extrapolation and is not written. Its `SPEC_FIELD_MISSING` entry names the band and the lines outside it. A
  constant-index glass (`CONSTANT_INDEX`, as an imported glass no catalog names) has no V_d.
- `DIR/manufacturing.csv` (one row per element, `front_*`/`back_*` columns) and `DIR/manufacturing.md` (summary,
  one table per element with sources, missing fields): UTF-8, LF, the same bytes on every platform.
- `DIR/loss-log.json`: the `export zmx` loss log shape with `export: "manufacturing"`. It holds the Engine's table
  entries (`source: "engine"`) and the kit's (`source: "kit"`): `SPEC_FIELD_MISSING` (DEGRADED, one per element and
  field) and `COATING_PERFORMANCE_ONLY` (a model coating is simulation data, not a coating specification).

## Exit codes

- 0 `EXPORTED`.
- 1 `REFUSED`: only `DIR/loss-log.json` is written, never a table without an element. The Engine refuses a folded,
  decentred or tilted system (`NON_COAXIAL_POSE`, `REFLECTION_UNSUPPORTED`, ...); the kit refuses a lens it cannot
  build (`GLASS_BODY_INVALID`, ...) or a table/part disagreement (`TABLE_PART_MISMATCH`).
- 4: an input error on stderr: `PROJECT_INVALID`, `CONFIGURATION_REQUIRED`/`CONFIGURATION_UNKNOWN` (loss log kept),
  `SPEC_INVALID`, `SPEC_PART_UNKNOWN`, `REQUIREMENTS_INVALID`, `OUTPUT_EXISTS`.

## Limits

Rows are keyed by component instance id. The Engine has no stable element uid yet, so renumbering components
renames rows. Tolerance study results are not joined. XLSX and PDF are not written; open the CSV in a spreadsheet.
