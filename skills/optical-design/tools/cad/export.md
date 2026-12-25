# cad export: lens parts for a fabrication shop

`os-optics-kit cad export P.json --lens ID --out DIR [--spec SPEC.json]` writes, per glass element, a millimetre
STEP solid and one ISO 10110 drawing as PDF (print) and DXF (editable), plus `export.json`. A run directory works as
`P.json`.

Make these files when the user asked for parts, drawings or production. Otherwise offer them as a next step
(`workflows/delivery-depth.md`).

## Select

- `--lens L1` (component), `UNIT/L4` (compound member), `D1` (every glass of a cemented doublet: `D1:G1`, `D1:G2`),
  `UNIT` (all its lenses); repeat or comma-separate.
- Unknown id: `ELEMENT_NOT_FOUND`, exit 4 (lists `lens_ids`). `--configuration ID` for multi-configuration Projects.

## Spec

The Project has no tolerances, so manufacturing values come only from `--spec` (schema `os-optics-kit.lens-spec`,
version 1): `defaults` for every part (`surfaces: {"*": ...}`), `parts` keyed by element id. Part: `part_number`
(file names), `revision`, `title`, `material` (`designation`, `0/`, `1/`, `2/` texts),
`centre_thickness_tolerance`, `outline_tolerance` (number = ± mm, or `{"plus", "minus"}`), `centering` (`4/`).
Surface (`S1`...): `radius_tolerance` (`{"mm"}`, `{"plus","minus"}`, `{"percent"}`), `form` (`3/`),
`imperfections` (`5/`), `laser_damage` (`6/`), `coating`, `chamfer` (`{"width_mm","angle_deg"}` or `"none"`),
`roughness`, `diffractive_tolerance` (text, diffractive surface only). `null` hides a default. An unclear ISO text
(`5/ 60-40`) is drawn as written and listed in `indications_not_read`: ask the user.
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
- `part_id`: from the nominal part, so it survives renumbering; the same in every file and in `export
  manufacturing`. `specification.indications`: each ISO text in fixed units.
- STEP: part frame (+Z = model axis from S1, S1 vertex at origin); planes, spheres, cylinders, pure conics, axicons exact;
  aspheres as B-splines within `--max-deviation` (default 0.0001 mm, `geometry.approximations`). No chamfers.
- Diffractive surface: the drawing and `geometry.surfaces[].diffractive` hold phase, order and relief as the Project
  states them; the STEP solid and the views are the base surface (`not_in_solid`). Tell the user.
- `omitted`: what the Project states and the files do not hold, such as `scatter`.
- Drawing callouts: `drawing.callouts` (feature, text, exact `nominal`, tolerance, `limits_mm`). Model values print
  exactly on PDF and DXF, never rounded, so limits hold the STEP nominal; only the reference edge thickness is rounded. `DIMENSION_NOT_EXACT` / `DRAWING_DOES_NOT_FIT`: that element is
  `INCOMPLETE`; `details.layout` says what does not fit (shorten the spec's notes).
  A tolerance leaving a lower limit <= 0: `SPEC_INVALID`.

Guide: `docs/en/cad.md` ("Export lens parts").
