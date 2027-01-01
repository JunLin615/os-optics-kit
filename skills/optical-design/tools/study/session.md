# study: session evaluator and kept runs

Read this page before choosing `--evaluator session` for `sweep`, `sensitivity`, `tolerance`,
`study candidates` or `study run`. Guide: `docs/en/studies.md`, "Session evaluator and kept runs".

## What it does

One Engine `EvaluationSession` per worker process evaluates every sample, asking only for
`requirements` and `solid_check` (and `surface_exposures` when a part states a power rating). A target
reported `CAPABILITY_NOT_COMPUTED` can extend that evaluation with `plane_bounds`, then `complete`
(`evaluation.extended`). No `samples/<id>/run` is written.

To bound optional extensions, set `--session-scope minimal` when planning. It keeps undecided values.
Choose `plane_bounds` to permit power probes, or `complete` to also allow the full evaluation if needed.
An explicit scope selects the session evaluator. Omit the option for the existing behavior. In Python,
use `outputs={"session_scope":"minimal"}`. For individual receiver measurements see `tools/observe.md`.

- Same outcomes, statuses, target values, assessments, warnings and hashes of project, input and Engine
  build as `run_project`; the record's `result_hash` is its own. `evaluation.not_computed` lists what was
  skipped (power ledger, untraced light, plane bounds, run record, view); `summary.json` `evaluation`
  states it. No plane `power_upper_bound_W` where no target needed one; `budgets_exhausted` omits a
  budget only a skipped part exhausted (untraced-light probes): an empty cell says nothing about it.
- Invalid optical solids: the `run_project` refusal record (`RUN_REFUSED`, `evaluation.fallback`).
  Limits, Ctrl-C, refusals: as `run_project`.
- Compensated tolerance: every as-built, solver and compensated evaluation uses the session.

## Kept runs

`--keep-runs none|failed|best|all` (default `none`) then makes one complete `run_project` run per chosen
sample, serially, verifies it (`project verify`) and compares it with the record (`kept_run`:
`verified`, `agrees`, `differences`). `failed`: FAIL, OUT_OF_MODEL, UNKNOWN. `best`: the sweep's best
sample, the nominal `s0000` of sensitivity and tolerance; refused for candidates. A kept run costs a
complete run (minutes on an aspheric lens on os-optics 0.15.0). `--evaluator run_project` accepts
only `all`.

## Resume

The mode is in the study identity: `--resume` without `--evaluator` keeps it; the other mode is refused
(`STUDY_IDENTITY_CHANGED`, `saved_evaluator`); plan again with `--overwrite`. A resume re-checks kept
runs: one that no longer verifies is made again, a narrower rule removes runs.

## When it pays

Many samples whose complete run does work the requirements never read (untraced light, power ledger,
run files). Check a pilot: `timing.run_s` with each evaluator. Use `run_project` when you need every
run's files, ray data or plane power bounds.
