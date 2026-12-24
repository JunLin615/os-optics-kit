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

- For DFM, DFA and DFT (可制造性), run `dfx check P.json`.
- Before `cad export`, screen requested tolerances with `--requirements`, `--spec`.
- Actual focus, air gaps, seats and hood clearance use `dfx pose`. See `tools/dfx/pose.md`.
- Use `--overlay` for custom limits. See `tools/dfx/profile.md`.

## When not to use

- Prices, quotes, lead times: out of scope.
- Optical tolerance effects: `tools/tolerance.md`. Assembly planning: `os-optics assembly plan` (dfx reads its findings).

## Inputs

- `check SOURCE`: Project JSON, saved run dir (`--project P.json` checks P, records freshness) or assembly plan dir.
- `--family dfm,dfa,dft|all` (default all); `--rule ID`, `--skip ID`, `--lens ID`; `--plan DIR` (DFA plan findings).
- `--requirements REQ.json` (`os-optics-kit.dfx-requirements`: CT, outline, form PV/RMS, slope error, radius
  tolerance, `chamfer`, `polishing_overrun_mm` per part and surface); `--spec SPEC.json` (`cad export`). Fringe
  and ISO texts are not read.
  A limit compares only a request of its definition; the bundled ones: slope error over `window_mm` 1, form with
  `form.definition` `IRREGULARITY` (not `TOTAL`) within the clear aperture, round parts. Else NOT_EVALUATED.
- `chamfer` (`{"width_mm","angle_deg"}`: face width, angle to the surface; also in `--spec`) lowers edge and minimum
  thickness (round parts). `polishing_overrun_mm` adds domain `OVERRUN` (no bundled limits).
- `--profile NAME|FILE|DIR` (default `public-screening` for `check`), `--overlay FILE|DIR` (repeatable), `--process ID` (forced
  on every measurement; default by shape: spheres and planes CONVENTIONAL_POLISHING, aspheres CNC_ASPHERE).
- `--out DIR` (default `./dfx`), `--overwrite`, `--fail-on none|warning|unknown|fail`.
- No Engine needed: `dfx metrics`, `dfx rules list|show|validate`, `dfx profile validate|show|export|import`.

## Outputs

- Files dfx.json, dfx.md, dfx.csv in `--out`; stdout: `worst_status`, `counts`.
- `summary.status`, `summary.by_family`; `rows[]`: `rule_id`, `subject.id` (`L1`, `L1/S1@CLEAR`),
  `metric.value`/`state`, `limit` (id, value, policy, sources), `outcome`, `status`, `reason`,
  `message`; `coverage.rules[]`: `state`, `disabled_subjects` (no row).
- Outcome (status): PASS; ADVISORY (WARNING); MANUAL_REVIEW (UNKNOWN); FAIL; NOT_EVALUATED (UNKNOWN, or
  OUT_OF_MODEL_SCOPE) with a `reason` (`NO_LIMIT_IN_SCOPE`, ...); NOT_APPLICABLE. Nothing missing is PASS.
- Exit 0 whenever a report is written, 1 only through `--fail-on`, 4 refused (`{"error"}` on stderr).

## Minimal example

```sh
os-optics-kit dfx check P.json --requirements req.json --family dfm,dft --out dfx
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

## Limits

- `public-screening`: published typical capabilities, not supplier approved, no expanded uncertainty.
  Report its id and status.
- DFM surfaces: PLANE, SPHERE, CONIC, EVEN_ASPHERE; others are OUT_OF_MODEL_SCOPE. Facts are certified: EXACT, or
  BOUNDED (a limit inside is not decided).
- DFA: body overlap, light-path contact and a plan's Engine ERROR findings (`DFA.PLAN_ERRORS`) are HARD.
- DFT counts: geometric feasibility of one real setup; T/(2U) needs an overlay U bound by `applies_to`/`subjects`.
- Guide: `docs/en/dfx.md` in the kit repository.

## Version

0.2.0 adds `pose` and finite rim evidence.
0.1.0: first version.
