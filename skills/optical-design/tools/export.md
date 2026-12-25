---
name: export
description: Export a coaxial Project's whole optical system as a sequential .zmx subset or a lens manufacturing table, or a tolerance budget and yield from saved tolerance and sensitivity studies, each with a loss log. Compare an exported and re-imported file with its source Project.
version: 0.4.0
command: os-optics-kit export
requires: os-optics>=0.19,<0.20
kind: tool
---

# export

## When to use

Hand a finished coaxial design to someone who works in a sequential lens program, or keep a text record of its
surfaces in sequence. `export tolerance-report` turns a `tolerance` study, and optionally a `sensitivity` study, into a
budget per target, a yield and the compensators: `tools/export/tolerance-report.md`. Lens
manufacturing table: `tools/export/manufacturing.md`. Check that a file kept the design: `tools/export/compare.md`.

## When not to use

Lens solids and drawings are `cad export` (`tools/cad/export.md`). A folded, decentred or tilted
system, a mirror, a freeform surface, a gradient index or a multi-configuration file is not written: the command
refuses it and the loss log says why.

## Inputs

Give the Project or a run directory, and `--out DIR` (new or empty, or `--overwrite` to replace this command's own files). A Project
with configurations needs `--configuration ID`. `--glass name` (default) writes a public catalog glass by its
designation; `--glass model` writes every glass as a model glass (n_d, V_d). `--catalog FILE` names the public
optical catalog for glass names and the read-back (default: the active catalog).

## Outputs

`DIR/system.zmx`: the writer's text byte for byte (CRLF). `DIR/surface-table.json`: the surface table it was
written from. `DIR/loss-log.json`: the inputs and their SHA-256 (without `--catalog`, the release the writer used and
the active one), the producer (kit, Engine version and build), each file's SHA-256, and every entry
`{source, code, status, where, field, detail}`. `status` is `EXACT`, `DEGRADED`
(written as a valid approximation; `detail` says what changes) or `REFUSED`. `read_back` reports the Engine's own
reader reopening the file. That reader is not independent.

Exit 0 is `EXPORTED`; `export_status` is the worst entry (`EXACT` or `DEGRADED`) and `degraded` lists the codes.
Exit 1 is `REFUSED`: no `.zmx` or surface table is written, only the loss log, and `refused.shown` names each code with its
component, surface or field (for example `NON_COAXIAL_POSE` at `M1`); `refused.details` says why and what to do, in the
same order. Exit 4 is an input error on stderr. An invalid
Project (`PROJECT_INVALID`) or an unknown or missing `--configuration` (`CONFIGURATION_UNKNOWN`,
`CONFIGURATION_REQUIRED`) also writes the loss log. The Engine needs `os_optics.prescription.export_prescription`;
else `ENGINE_FEATURE_UNAVAILABLE`.

## Minimal example

```sh
os-optics-kit import-prescription objective.zmx --out objective.json
os-optics-kit export zmx objective.json --out objective-zmx
os-optics-kit export compare objective.json objective-zmx/system.zmx --out objective-check
os-optics-kit export manufacturing objective.json --out objective-mfg
os-optics-kit export tolerance-report --tolerance tol --sensitivity sens --out tol-report
```

## Limits

The file is a subset of the format, written for the engine's own reader; no lens program is installed or claimed to
open it. Field weights are not stored in a Project, so the file leaves them to the target's default
(`FIELD_WEIGHTS_UNKNOWN`).

## Version

0.4.0 adds `export compare`, and the tolerance studies and workbook of `export manufacturing`.
0.2.0 adds `export tolerance-report`.
