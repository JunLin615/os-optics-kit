---
name: report
description: Assemble a factual Markdown and JSON report from a sweep study or saved runs without rerunning - identity, inputs, edits, target outcomes, counts with denominators, diagnostics, freshness, plots and an artifact list with sha256. Use it to hand results to a person.
version: 0.3.0
command: os-optics-kit report
requires: os-optics>=0.19,<0.20
kind: tool
---

# report

## When to use

- A study or a set of runs is finished and needs a reviewable record with links and hashes.
- An edit's change record should appear next to its results (`--changes`).

## When not to use

- Deciding from numbers in a script: read `summary` / `compare` JSON directly.
- Making plots: run `plot` first, then link them with `--plots`.

## Inputs

- `--evidence INDEX.csv` adds measured and missing items, hash checks and optional standalone
  `--bundle FILE.zip`. See `tools/report/evidence.md` for columns and `--verify`.
- `--radiometry FILE --disk-radius-mm R` adds a saved radiometric comparison. See
  `tools/report/radiometry.md`. Both options also work without a run or study.
- `PATH ...`: one study directory (from `sweep`, `sensitivity` or `tolerance`), or run directories.
- `--project CURRENT.json`: freshness of every run (a historical PASS is labelled `HISTORICAL PASS`); a
  study gets one record (`CURRENT` when its base Project or a sample is the current Project).
- `--plots PNG_OR_DIR ...`: plot files or directories to link.
- `--changes NEW.changes.json`: the change record written by `edit`.
- `--out DIR`: default `STUDY_DIR/report`, or `./report` for run directories.

## Outputs

`DIR/report.md` and `DIR/report.json` (links relative to DIR). Stdout: paths, kind, counts, best sample
or no-feasible outcome, diagnostics, numbers of artifacts and plots. Exit 0 written, 4 invalid input.

## Minimal example

```
os-optics project example --kind focus > project.json
os-optics project run project.json --out-dir run
os-optics-kit report run --project project.json --out report
```

For a study: `os-optics-kit report study --project project.json --plots study/plots`.

## Limits

- Study reports compare the plan, CSV, sample records, Project file hashes and summary. A discrepancy
  stops the report. SAVED_RUN also checks the saved run and its result. SESSION_ATTACHMENT checks the
  separate complete run kept for a session. RECORD_ONLY has no saved run to verify. NOT_RUN has no
  evaluation. An unexecuted sample cannot supply a Project for evidence.
- For grouped physical samples, each result_binding records VERIFIED and the original digest, or
  MISSING with a RESULT_BINDING_MISSING warning. Older records remain readable. Report generation
  never creates a missing digest and refuses a conflicting digest, even without a run directory.
- Numbers are copied from the saved files; nothing is interpreted beyond the computed comparisons.
- From Python, `os_optics_kit.build_report.build_report(..., sections=[...], artifacts=[...])` adds your
  own sections and files.

## Version

0.3.0 (os-optics-kit 0.10.0) adds evidence, portable verification and radiometry.

0.2.0 (os-optics-kit 0.2.0), verified with os-optics 0.13.0 and catalog release 2026-10-28.1.
