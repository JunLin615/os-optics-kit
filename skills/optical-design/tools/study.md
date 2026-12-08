---
name: study
description: Run independent Engine evaluations as a resumable study, serially or in worker processes; plan, execute, aggregate and present as separate steps. Use it for sweeps, tolerance samples, candidate Projects and batches handed over by your own search code.
version: 0.4.0
command: os-optics-kit study
requires: os-optics>=0.15,<0.16
kind: tool
---

# study

## When to use

- Many independent evaluations: sweep points, tolerance samples, candidate Projects, a multistart or an
  optimiser's batch; `--workers N` when a pilot shows it pays.
- Resume a study (`--resume`); aggregate and present saved samples without the Engine.
- Agent recipe (pilot, workers, refinement): `tools/study/recipe.md`.

## When not to use

- One run: `os-optics project run`. A sequential optimiser: `optimize`, or your own loop on
  `os_optics_kit.study.evaluation_adapter` (`docs/en/evaluation-adapter.md`).

## Inputs

- A planned study directory: `sweep`, `sensitivity` or `tolerance` with `--plan-only`, or
  `study candidates P1.json P2.json ... --out DIR [--targets ID ...]`. `zoom --study` writes and runs one. A compensated `tolerance` plan: run its `next`.
- Python: `os_optics_kit.study` `make_request`, `plan_study`, `study_header`, `execute_study`,
  `collect_records` (replaceable evaluator, scheduler); `evaluation_adapter` (above).

Commands: `study run DIR [--workers N|auto] [--resume] [--time-limit-s S] [--max-memory-mib M]
[--scheduler serial|process] [--evaluator run_project|session|module:function] [--keep-runs RULE]`;
`study status DIR`; `study aggregate DIR [--no-plots] [--no-report]`; `study bench`. Study tools
share these (`--evaluator run_project|session`) and `--plan-only`.

## Outputs

`study.json` (identity, execution), `plan.jsonl`, `requests/`, `samples/<id>/{project.json, run/,
sample.json}`, `journal.jsonl`, then `table.csv` and `summary.json` in plan order. Each record has
`state` (`COMPLETED`, `REFUSED`, `FAILED`, `CANCELLED`, `NOT_RUN`), outcome, `timing`,
`peak_memory_bytes`, `worker`, `evaluator`. Exit codes of the planning tool; 130 cancelled (running
samples `CANCELLED`, the rest `NOT_RUN`).

## Minimal example

`sweep.json`: `tools/sweep.md`.

```
os-optics project example --kind focus > project.json
os-optics-kit sweep sweep.json --out study --plan-only
os-optics-kit study run study --workers 4
os-optics-kit study status study
os-optics-kit study run study --resume
os-optics-kit plot sweep study --y target:spot_radius
```

## Limits

- Results equal the serial run (hashes, values, order); only timing fields differ.
- `--evaluator session` (requirements, no `run/`): `tools/study/session.md`.
- A worker costs about 4 s and 150 MiB to start; `--workers auto`: recipe.md.
- Limits act at Engine checkpoints; a worker busy 5 s past its time limit is terminated.
- `study run` refuses a changed Engine build, catalog release or evaluator mode (plan again with
  `--overwrite`). A resume keeps `COMPLETED` / `REFUSED` samples (same request, named evaluator).
- During an execution, another one, planning and `study aggregate` are refused (`STUDY_RUNNING`).
- Readers refuse a study with nothing to read (`STUDY_NOT_RUN`, ...; run its `next`);
  `study aggregate` of a partly executed study exits 2 `INCOMPLETE`.

## Version

0.4.0 (unreleased): `--evaluator session`, `--keep-runs`.
0.3.0 (os-optics-kit 0.5.0): evaluation adapter, zoom, compensated tolerance.
0.2.0 (os-optics-kit 0.4.0): readers name the next step for an unexecuted study.
0.1.0 (os-optics-kit 0.4.0), verified with os-optics 0.13.0 and catalog release 2026-10-28.1.
