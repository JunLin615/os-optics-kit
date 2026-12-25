# cad export: lens parts for a fabrication shop

`os-optics-kit cad export P.json --lens ID --out DIR [--spec SPEC.json]` writes, per glass element, a STEP solid (mm)
and one ISO 10110 drawing as PDF and DXF, plus `export.json`. `P.json` may be a run directory.

Do this when asked for parts, drawings or production; else offer it (`workflows/delivery-depth.md`).

## Select

- `--lens L1` (component), `UNIT/L4` (compound member), `D1` (every glass of a cemented doublet: `D1:G1`, `D1:G2`),
  `UNIT` (all its lenses); repeat or comma-separate.
- Unknown id: `ELEMENT_NOT_FOUND`, exit 4 (lists `lens_ids`). `--configuration ID` for multi-configuration Projects.

## Spec

`cad spec P.json --out SPEC.json` starts one. After an edit: `cad spec NEW.json --from SPEC.json --out SPEC2.json` puts each
entry at the lens its `part_id` names; `CHECK`/`LEFT_OUT` (exit 2): check
the old values against the changed lens and report it. `SPEC_PART_MISMATCH` (exit 4): an
entry is for another lens; do its `next`, never drop the `part_id`.

Manufacturing values come only from `--spec` (schema `os-optics-kit.lens-spec`, version 1): `defaults` for every part
(`surfaces: {"*": ...}`), `parts` keyed by element id. Part: `part_number`
(file names), `revision`, `title`, `material` (`designation`, `0/`, `1/`, `2/` texts),
`centre_thickness_tolerance`, `outline_tolerance` (number = ± mm, or `{"plus", "minus"}`), `centering` (`4/`).
Surface (`S1`...): `radius_tolerance` (`{"mm"}`, `{"plus","minus"}`, `{"percent"}`), `form` (`3/`),
`imperfections` (`5/`), `laser_damage` (`6/`), `coating`, `chamfer` (`{"width_mm","angle_deg"}` or `"none"`),
`roughness`, `diffractive_tolerance` (text). `null` hides a default. Report `indications_not_read` (unclear ISO texts).
Bad field: `SPEC_INVALID`; key naming no lens: `SPEC_PART_UNKNOWN`.

Required for production: outline, centre thickness and radius tolerances, `4/`, and per surface `3/` and `5/`, plus a
coating where the model coats, and for a diffractive surface its relief (in the Project) and `diffractive_tolerance`.
Anything missing: `QUOTATION_DRAFT`, listed on the drawing and in `specification.missing`. No value is invented.

## Results

- Element `status`: `EXPORTED`, `QUOTATION_DRAFT`, `UNSUPPORTED` (`problems` codes, no files): thin lens,
  Zernike/XY/biconic/toroid surface, shaped clear aperture, reflecting surface, GRIN or birefringent glass,
  rectangular own edge, a field unknown to this kit (`FIELD_UNSUPPORTED`). `INCOMPLETE`: checked STEP only,
  `missing_files` names the drawing; never a production set.
- Overall: `EXPORTED` exit 0; `QUOTATION_DRAFT`, `INCOMPLETE`, `NOTHING_EXPORTED` exit 2; refusal exit 4.
- `part_id`: from the nominal part (glass index included), survives renumbering; also in `export manufacturing`.
- STEP: part frame (+Z = model axis from S1, S1 vertex at origin); exact except aspheres: B-splines within
  `--max-deviation` (default 0.0001 mm, `geometry.approximations`). No chamfers.
- Diffractive surface: the drawing and `export.json` hold phase, order and relief; the STEP solid and the views
  are the base surface (`not_in_solid`). Tell the user.
- `omitted`: stated in the Project, not in the files (`scatter`).
- `drawing.callouts`: feature, text, exact `nominal`, tolerance, `limits_mm`. `DIMENSION_NOT_EXACT` /
  `DRAWING_DOES_NOT_FIT`: that element is `INCOMPLETE`; `details.layout` says why (shorten the spec's notes).
  A tolerance leaving a lower limit <= 0: `SPEC_INVALID`.

Guide: `docs/en/cad.md` ("Export lens parts").
