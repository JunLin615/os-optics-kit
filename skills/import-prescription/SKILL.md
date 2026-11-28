---
name: import-prescription
description: Convert a sequential .zmx, .seq or .len prescription to a native Project and inspect or trace it with OS Optics.
version: 0.1.0
command: os-optics-kit import-prescription
requires: os-optics>=0.14,<0.15
kind: tool
---

# import-prescription

## When to use

Start from a sequential text prescription (`.zmx`, `.seq` or `.len`) and continue with native Project tools.

## When not to use

Open an existing Project directly with `os-optics-kit edit PROJECT --describe` or `os-optics-kit view PROJECT`. For a CSV surface table use the Engine's `os-optics project import-prescription --help`.

## Inputs

Give the source path. If a glass is unresolved in the active catalog, use `--catalog FILE` with an OS Optics public catalog JSON containing the specified material. `--out FILE` selects the Project destination. The default is `<stem>.project.json` alongside the source. Use `--overwrite` to replace an earlier output after a successful import.

## Outputs

Exit 0 writes the native Project and prints `status` (`IMPORTED`), `project` (absolute path) and `next_command` (an argument array for checking it). Exit 4 prints a JSON `error` on stderr. For a prescription refusal, inspect `error.problems` for the Engine's reason and source location when available.

## Minimal example

```sh
os-optics-kit import-prescription objective.zmx
os-optics project check objective.project.json
os-optics project run objective.project.json --out-dir run
os-optics-kit summary run
```

## Limits

Requires an Engine build with `os_optics.prescription.read_prescription_project`. Supported surface types, materials and file records depend on the Engine reader. Review the imported Project's source and observation definitions before using the simulation for a design decision.

## Version

0.1.0 adds prescription file import.
