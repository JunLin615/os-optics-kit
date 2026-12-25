---
name: dfx
description: Screen a Project for manufacture (DFM), assembly (DFA) and test (DFT). Check finite rims, seats and clearances at a signed focus command.
version: 0.2.0
command: os-optics-kit dfx
requires: os-optics>=0.19,<0.20
kind: tool
---

# dfx

## When to use

- DFM, DFA and DFT (可制造性): `dfx check`.
- Before `cad export`: `--requirements`, `--spec`.
- Actual focus, air gaps, seats, hood clearance: `dfx pose`, `tools/dfx/pose.md`.
- Custom limits: `--overlay`, `tools/dfx/profile.md`.

## When not to use

- Prices, quotes, lead times: out of scope.
- Optical tolerance effects: `tools/tolerance.md`. Assembly planning: `os-optics assembly plan` (dfx reads its findings).

## Inputs

- `check SOURCE`: Project JSON, saved run dir (`--project P.json` checks P, records freshness) or assembly plan dir.
  Only a run gives the angles of incidence (`FAB.AOI.*`).
- `--family dfm,dfa,dft|all` (default all); `--rule ID`, `--skip ID`, `--lens ID`; `--plan DIR` (DFA).
- `--requirements REQ.json` (`os-optics-kit.dfx-requirements`: CT, outline, form, slope error, radius tolerance,
  chamfer, overrun, mount opening per part and surface); `--spec SPEC.json` (`cad export`). ISO `3/A(B/C)` in
  `form.indication` or spec: B is the PV (default 546.07 nm). `form.text` is not read.
  Bundled limits: slope error over `window_mm` 1; form `definition` `IRREGULARITY` in the clear aperture, round parts.
- `chamfer` (`{"width_mm","angle_deg"}`: face width, angle to surface; also in `--spec`) lowers edge and minimum
  thickness (round parts). `polishing_overrun_mm` adds domain `OVERRUN` (no bundled limits).
  `mount_opening_diameter_mm` (ring or seat bore) feeds `FAB.CA.MOUNT.MIN`.
- `--profile NAME|FILE|DIR` (default `public-screening`), `--overlay FILE|DIR` (repeatable), `--process ID` (default by
  shape: spheres and planes CONVENTIONAL_POLISHING, aspheres CNC_ASPHERE).
- `--out DIR` (default `./dfx`), `--overwrite`, `--fail-on none|warning|unknown|fail`.
- Without the Engine: `dfx metrics|rules|profile`.

## Outputs

- dfx.json, dfx.md, dfx.csv in `--out`; stdout: `worst_status`, `counts`.
- `summary.status`, `summary.by_family`; `rows[]`: `rule_id`, `subject.id` (`L1/S1@CLEAR`), `metric.value`/`state`,
  `limit`, `outcome`, `status`, `reason`, `message`; `coverage.rules[]`: `state`, `disabled_subjects` (no row).
- Outcome (status): PASS; ADVISORY (WARNING); MANUAL_REVIEW (UNKNOWN); FAIL; NOT_EVALUATED (UNKNOWN, or
  OUT_OF_MODEL_SCOPE) with a `reason` (`NO_LIMIT_IN_SCOPE`, ...); NOT_APPLICABLE. Nothing missing is PASS.
- Exit 0 when a report is written, 1 only through `--fail-on`, 4 refused (`{"error"}` on stderr).

## Minimal example

```sh
os-optics-kit dfx check P.json --requirements req.json --family dfm,dft --out dfx
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

## Limits

- `public-screening`: published typical capabilities, not supplier approved. Report its id, status.
- DFM surfaces: PLANE, SPHERE, CONIC, EVEN_ASPHERE; others OUT_OF_MODEL_SCOPE. A limit inside a BOUNDED interval
  is not decided.
- A bare Project leaves `FAB.AOI.*`, `FAB.CA.MOUNT.MIN` NOT_EVALUATED (UNKNOWN): give data or `--skip`.
  Angles hold for the recorded rays only.
- HARD: body overlap, light-path contact, a plan's ERROR findings (`DFA.PLAN_ERRORS`).
  `DFA.PLAN_INSERTION`: straight-down insertion in plan order. Tool access: not evaluated.
- DFT counts: geometric feasibility; T/(2U) needs an overlay U bound by `applies_to`/`subjects`.
- Guide: `docs/en/dfx.md` in the kit repository.

## Version

0.2.0 adds `pose` and finite rim evidence.
0.1.0: first version.
