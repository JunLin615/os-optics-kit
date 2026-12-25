---
name: compare
description: Compare saved runs, or the samples of a sweep study, by target and observation-plane ID without rerunning; lists differing inputs, deltas to a reference run and, with a current Project, each run's freshness. Use it to explain what an edit changed.
version: 0.3.0
command: os-optics-kit compare
requires: os-optics>=0.19,<0.20
kind: tool
---

# compare

## When to use

- Before/after an edit: which targets, plane powers and inputs differ.
- Check whether saved runs are still CURRENT for the Project you now have.

## When not to use

- One run only: use `summary`. Charts: use `plot`. A written report: use `report`.

## Inputs

- `PATH ...`: run directories (each holds `manifest.json`) or study directories written by `sweep`. A run of a
  Project with configurations: `RUN/configurations/A RUN/configurations/B`.
- `--labels a,b`, `--reference LABEL` (default: first run), `--targets a,b` (ids deciding outcomes),
  `--value-use reported` (deltas of every finite value; each cell names its `value_kind`).
- `--project CURRENT.json`: report freshness CURRENT / HISTORICAL / UNDETERMINED with engine reasons;
  the samples of a study share one record (`study_freshness`).
- `--out DIR`: also write `compare.json` and `compare.csv`.
- `compare A B --paired` checks grouped tolerance samples before counting gains and losses. For holdout
  commitments, reuse of stored physical errors and selective review, see `tools/compare/paired.md`.

## Outputs

Stdout: runs with outcome, status, freshness, `integrity` (whether the run's files verify) and identity;
a run directory the Engine cannot read is an `ERROR` entry (`RUN_NOT_READABLE`); targets by ID with values, units, statuses
and deltas to the reference; observation planes (power, arriving beams); input differences keyed by
object ID and the changed value, inside lists too (`model:L1.model.surfaces[S2].radius_mm`,
`pose:L2.position_mm[0]`; elements by `*_id`, else by index); a list element only some runs have is
one input, as is a reorder of `*_id` elements (`model:L1.model.surfaces`, its ids in each run's order); only
number lists over 200 characters are a hash (at most 8 runs and 10 differences
shown; the files hold everything).
Exit 0 compared, 4 invalid input.

## Minimal example

`edits.json`:

```
[{"op": "transform", "selector": {"ids": ["L1"]}, "frame": {"component": "L1"},
  "translation_mm": [0, 0, {"value": 500, "unit": "um"}]}]
```

```
os-optics project example --kind focus > project.json
os-optics project run project.json --out-dir run
os-optics-kit edit project.json --edits edits.json --out moved.json --run run-moved
os-optics-kit compare run run-moved --labels base,moved --project moved.json --out cmp
```

## Limits

- Deltas are given only between exact applicable values in the same unit.
- A historical run keeps its result; its outcome is labelled, e.g. `HISTORICAL PASS`.

## Version

os-optics-kit 0.10.0: paired tolerance studies, holdout commitments and diagnostic review.

0.3.0: input differences open lists (surfaces by `surface_id`, numbers by index).
0.2.0 (os-optics-kit 0.2.0), verified with os-optics 0.13.0 and catalog release 2026-10-28.1.
