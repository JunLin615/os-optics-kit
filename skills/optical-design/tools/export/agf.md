# export agf: the glasses as an AGF catalog

`os-optics-kit export agf P.json --out DIR [--overwrite]` writes every glass the Project declares (`model_materials`)
whose index AGF states exactly. Not requested: offer it beside `export zmx` when the receiver lacks a catalog glass.

## Written, refused

- Written: a Schott power series (formula 1), a Sellmeier law of up to three terms (formula 2) or a Herzberger law
  (formula 3), on air wavelengths, relative to air at 20 C and 101325 Pa: a glass copied from the catalog. The record
  holds the Project's coefficients, `LD` band, a Schott dn/dT (`TD`), internal transmittance (`IT`).
- Refused, left out (exit 1): `AGF_INDEX_CONVENTION` (no `index_reference`: vacuum wavelengths, absolute index; or
  other reference air; not refitted), `AGF_LAW_UNREPRESENTABLE` (constant index, table, temperature law, more terms),
  `AGF_MEDIUM_UNREPRESENTABLE` (crystal, gradient index).
- `DEGRADED`: `AGF_BAND_ROUNDED` (a band narrower than its law's, rounded inward to 1e-6 um),
  `AGF_FIELD_NOT_WRITTEN` (scalar or extinction loss, scattering, dn/dT temperatures), `AGF_ED_NOT_STATED` (`ED 0 0 0 0
  1`: no expansion, density, partial dispersion), `AGF_TD_REFERENCE_AIR` (a dn/dT referred to another
  temperature than 20 C: AGF reads `CD` relative to air at `TD`'s temperature, a few 1e-6 off).

## Outputs

- `DIR/glasses.agf`: ASCII, CRLF. `NM` n_d / V_d are the law's at the d, F, C air lines; `GC` is the material id.
- `DIR/loss-log.json`: the `export zmx` shape with `export: "agf"`, `materials` (id, AGF name, formula, written) and
  `read_back`: the Engine's AGF reader reopened the file and every glass was compared (`EQUAL`). A difference
  (`AGF_READ_BACK_DIFFERENT`) keeps the file from being written.

## Exit codes

0 every glass written. 1 a glass refused (the others are written; none written: only the loss log). 4 an invalid
Project (`PROJECT_INVALID`), `OUTPUT_EXISTS`, or an Engine without the AGF reader (`ENGINE_FEATURE_UNAVAILABLE`).

## Limits

The reader is the Engine's own, not a lens program; none is claimed to open the file. AGF states no air model.
