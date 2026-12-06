---
name: dfx
description: Opt-in screening of a Project's lens elements, optical bodies and assembly plan for manufacture (DFM), assembly (DFA) and test (DFT) against a capability profile; one row per rule and subject with outcome, limit and sources.
version: 0.1.0
command: os-optics-kit dfx
requires: os-optics>=0.15,<0.16
kind: tool
---

# dfx

## When to use

- Can the design be made, assembled or its surface form tested (DFM, DFA, DFT, 可制造性): `dfx check P.json`.
- Before `cad export` or a quote request: requested tolerances (`--requirements`, `--spec`) against typical
  capabilities.
- Your own or a supplier's limits: `--overlay`; editing profiles: `tools/dfx/profile.md`.

## When not to use

- Prices, quotes, lead times, yield, supplier commitments: out of scope.
- Optical tolerance effects: `tools/tolerance.md`. Assembly planning: `os-optics assembly plan` (dfx reads its findings).

## Inputs

- `check SOURCE`: Project JSON, saved run dir (`--project P.json` checks P, records freshness) or assembly plan dir.
- `--family dfm,dfa,dft|all` (default all); `--rule ID`, `--skip ID`, `--lens ID`; `--plan DIR` (DFA plan findings).
- `--requirements REQ.json` (`os-optics-kit.dfx-requirements`: CT, outline, form PV/RMS, slope error, radius
  tolerance per part and surface); `--spec SPEC.json` (`cad export`). Fringe and ISO texts are carried, never read.
  A slope error is a peak value over `window_mm`; the bundled limits hold over 1 mm, so another window or none is
  NOT_EVALUATED. State `form.definition` `IRREGULARITY` (power removed) or `TOTAL`: the bundled form grades compare
  only IRREGULARITY over at most the clear aperture. The bundled tolerance rows hold for round parts only.
- `--profile NAME|FILE|DIR` (default `public-screening`), `--overlay FILE|DIR` (repeatable), `--process ID` (forced
  on every measurement; default by shape: spheres and planes CONVENTIONAL_POLISHING, aspheres CNC_ASPHERE).
- `--out DIR` (default `./dfx`), `--overwrite`, `--fail-on none|warning|unknown|fail`.
- No Engine needed: `dfx metrics`, `dfx rules list|show|validate`, `dfx profile validate|show|export|import`.

## Outputs

- Files dfx.json, dfx.md, dfx.csv in `--out`; stdout: `worst_status`, `counts`, `families`, `profile`.
- `summary.status` (worst selected family), `summary.by_family`; `rows[]`: `rule_id`, `subject.id` (`L1`,
  `L1/S1@CLEAR`), `metric.value`/`state`, `limit` (id, value, policy, sources), `outcome`, `status`, `reason`,
  `message`; `coverage.rules[]`: `state`, `disabled_subjects` (no row).
- Outcome (status): PASS; ADVISORY (WARNING); MANUAL_REVIEW (UNKNOWN); FAIL; NOT_EVALUATED (UNKNOWN, or
  OUT_OF_MODEL_SCOPE) with a reason (`NO_LIMIT_IN_SCOPE`, `NO_QUALIFIED_UNCERTAINTY`, `NO_ASSEMBLY_PLAN`,
  `BOUNDARY_UNRESOLVED`, ...); NOT_APPLICABLE. Nothing missing is PASS; unselected families are in coverage only.
- Exit 0 whenever a report is written, 1 only through `--fail-on`, 4 refused (`{"error"}` on stderr).

## Minimal example

```sh
os-optics-kit dfx check P.json --requirements req.json --family dfm,dft --out dfx
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

## Limits

- `public-screening`: published typical capabilities and stated assumptions, not supplier approved, no expanded
  uncertainty; DISABLED rows (no public source) give no row. Report the profile id, version and status.
- DFM surfaces: PLANE, SPHERE, CONIC, EVEN_ASPHERE; cylinders, toroids, Zernike and thin lenses are
  OUT_OF_MODEL_SCOPE; no chamfer model. Surface and thickness facts are certified: EXACT, or BOUNDED (a limit
  inside is not decided).
- DFA: body overlap, light-path contact and a plan's Engine ERROR findings (`DFA.PLAN_ERRORS`) are HARD.
- DFT method counts are geometric feasibility of one real setup; T/(2U) needs an overlay U whose `applies_to` or
  `subjects` cover the surface.
- Guide: `docs/en/dfx.md` in the kit repository.

## Version

0.1.0: first version.
