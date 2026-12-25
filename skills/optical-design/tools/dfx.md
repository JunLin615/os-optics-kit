---
name: dfx
description: Screen a Project for manufacture (DFM), assembly (DFA) and test (DFT). Check finite rims, seats and clearances at a signed focus command.
version: 0.4.0
command: os-optics-kit dfx
requires: os-optics>=0.19,<0.20
kind: tool
---

# dfx

## When to use

- DFM, DFA, DFT (可制造性): `dfx check`.
- Before `cad export`: `--requirements`, `--spec`.
- Thinnest glass, closest optics (tilted, folded too): `dfx geometry P.json`.
- Actual focus, air gaps, seats, hood clearance: `dfx pose`, `tools/dfx/pose.md`.
- Custom limits: `--overlay`, `tools/dfx/profile.md`.

## When not to use

- Prices, quotes, lead times: out of scope.
- Optical tolerance effects: `tools/tolerance.md`. Assembly planning: `os-optics assembly plan`.

## Inputs

- `check SOURCE`: Project JSON, saved run dir (`--project P.json` checks P, records freshness) or assembly plan dir.
  Only a run gives the angles of incidence (`FAB.AOI.*`).
- `--family dfm,dfa,dft|all` (default all); `--rule ID`, `--skip ID`, `--lens ID`; `--plan DIR` (DFA).
- `--requirements REQ.json` (`os-optics-kit.dfx-requirements`: CT, outline, form, slope error, radius tolerance per
  part and surface); `--spec SPEC.json` (`cad export`). ISO `3/A(B/C)`: B is the PV (default 546.07 nm). Other ISO texts: `spec_texts`; own limits on `4/`, `5/`: an overlay.
  Notice of another lens's `part_id`: fix it first (`cad spec --from`).
  Bundled limits: slope error over `window_mm` 1; form `definition` `IRREGULARITY` in the clear aperture, round parts.
- `chamfer` (`{"width_mm","angle_deg"}`: face width, angle to surface; also in `--spec`) lowers edge and minimum
  thickness (round parts). `polishing_overrun_mm` adds domain `OVERRUN` (no bundled limits).
  `mount_opening_diameter_mm` (ring or seat bore) feeds `FAB.CA.MOUNT.MIN`, `access_regions` (a box per plan item)
  `DFA.PLAN_ACCESS`.
- `--profile NAME|FILE|DIR` (default `public-screening`), `--overlay FILE|DIR` (repeatable), `--process ID` (default:
  spheres, planes CONVENTIONAL_POLISHING; aspheres CNC_ASPHERE).
- `--out DIR` (default `./dfx`), `--overwrite`, `--fail-on none|warning|unknown|fail`.

## Outputs

- dfx.json, dfx.md, dfx.csv in `--out`; stdout: `worst_status`, `counts`.
- `summary.status`, `summary.by_family`; `rows[]`: `rule_id`, `subject.id` (`L1/S1@CLEAR`), `metric.value`/`state`,
  `limit`, `outcome`, `status`, `reason`, `message`; `coverage.rules[]`: `state`, `disabled_subjects` (no row).
- Outcome (status): PASS; ADVISORY (WARNING); MANUAL_REVIEW (UNKNOWN); FAIL; NOT_EVALUATED (UNKNOWN, or
  OUT_OF_MODEL_SCOPE) with a `reason`; NOT_APPLICABLE. Nothing missing is PASS.
- Exit 0 when a report is written, 1 only through `--fail-on`, 4 refused (`{"error"}` on stderr).

## Minimal example

```sh
os-optics-kit dfx check P.json --requirements req.json --family dfm,dft --out dfx
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

## Limits

- `public-screening`: published, not supplier approved.
- DFM surfaces: PLANE, SPHERE, CONIC, EVEN_ASPHERE; others OUT_OF_MODEL_SCOPE. No decision inside a
  BOUNDED interval.
- A bare Project leaves `FAB.AOI.*`, `FAB.CA.MOUNT.MIN` NOT_EVALUATED (UNKNOWN): give data or `--skip`.
  Angles: recorded rays only (each row states their reach).
- HARD: body overlap, light-path contact, `DFA.PLAN_ERRORS`.
  `DFA.PLAN_INSERTION`: straight down in plan order; sideways, threaded, barrel: not modelled. Access: declared only.
- Diffractive relief: not checked.
- DFT counts: geometric feasibility; T/(2U) needs an overlay U (`applies_to`).
- Guide: `docs/en/dfx.md`.

## Version

0.4.0: access regions, ray reach.
