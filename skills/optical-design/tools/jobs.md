---
name: jobs
description: Run Engine tasks and other numerical commands under one cumulative CPU budget, with cancellation, one retry and receipts a host can charge once.
version: 0.1.0
command: os-optics-kit jobs
requires: none
kind: tool
---

# jobs

## When to use

- A person or host set a CPU budget for the numerical work and named its run directory: put `jobs run` in front of
  each numerical command.
- Someone needs the measured user and system CPU time of a command, failed and cancelled work included.

## When not to use

- Ordinary work without a budget: run the command directly.
- Many samples of one plan: `tools/study.md`. Its worker estimates: `tools/study/budget.md`.
- Which designs are delivered: `guides/delivery.md`. The delivery ledger takes receipts from here.

## Inputs

- `init STATE --run-id ID --budget-us N --cores N [--wall-limit-us N]`: a new run. The limits never change.
- `run STATE --job NAME --kind KIND --input FILE --cwd . -- COMMAND`: a new NAME for each job. KIND is `optics`, `external`,
  `optimizer`, `proxy`, `tolerance` or `cache`. The result is standard output, or `--result FILE` written in
  `$OS_OPTICS_JOB_DIR`. `--remaining-us` limits this job. `--wait-s` waits for free cores.
- `--result-exits 1,2,3` for `os-optics project run`, `study imaging evaluate` and other commands whose exit code is a
  verdict (1 missed, 2 undecided, 3 out of model). Without it a design that misses its target is a `failed` job without result.
- `status STATE`, `cancel STATE --job NAME`, `receipts STATE --after SEQ`. `probe` shows what this machine can prove.
- `settle`, `stop` and `init --accept` are decisions of the host that owns the budget.

## Outputs

- One JSON document: `status`, `execution`, `user_us`, `system_us`, `result` (path), `run.remaining_us`, `run.first_stop`.
- Exit of `jobs run`: 0 `succeeded`, 1 `failed`, 2 `transient`, 3 `cancelled`, 4 refused (`{"error"}` on stderr). The verdict of
  the command is `exit_code`.
- `awaiting` names executions the host has to settle first. Until then a result is provisional and can be withdrawn.
- After `transient` the same request may run once more with `--attempt 2`. Nothing is retried automatically.
- `RUN_STOPPED` or `NO_ALLOWANCE`: a limit was reached or the host ended the run (`first_stop`). Stop the numerical work and
  report it.

## Minimal example

```sh
os-optics-kit jobs init run-cpu --run-id demo --budget-us 60000000 --cores 2
os-optics-kit jobs run run-cpu --job check --kind optics --input P.json --cwd . -- os-optics project paraxial P.json --components OBJ --wavelength-nm 587.56
os-optics-kit jobs status run-cpu
```

## Limits

- Linux and other POSIX systems. Windows cannot run jobs.
- Counters are read about 20 times a second, so a run can pass its budget slightly. `overrun_us` shows it.
- `local` measures a command you trust and contains nothing. Only `strict` proves containment.
- Work started outside `jobs run` is not measured. Say so when reporting the spend.
- Guide: `docs/en/numerical-jobs.md` in the kit repository.

## Version

0.1.0: first version.
