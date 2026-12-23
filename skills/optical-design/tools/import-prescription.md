---
name: import-prescription
description: Open sequential .zmx, .seq or .len prescriptions as native Projects. Audit optical identity, explicitly selected materials and rims, or check one focus of a five-line camera example.
version: 0.3.0
command: os-optics-kit import-prescription
requires: os-optics>=0.19,<0.20
kind: tool
---

# import-prescription

## When to use

Start from a sequential prescription file or directory. Use `--audit` to see the reader's decisions for each import.

## When not to use

Open a native Project with `os-optics-kit edit PROJECT --describe` or `os-optics-kit view PROJECT`. For a CSV surface table use the Engine's `os-optics project import-prescription --help`.

## Inputs

`--out FILE` defaults to `<stem>.project.json` beside the source. `--overwrite` replaces an existing file after a successful import. A directory uses `--out DIR` (default `<directory>-projects` beside it). Each .zmx, .seq and .len becomes `<stem>.project.json`. A name clash refuses the second source with `TARGET_NAME_CLASH`.

`--catalog FILE` selects a public catalog JSON. `--unknown-glass refuse` stops on a missing grade. Alternatively `--agf-map FILE` selects local AGF files by digest, grade and catalog tag, allowing only explicit substitutions. `--require-full-rims` refuses a change to the mechanical outline. `--rx-focus KEY` adapts one five-line camera JSON file using its inline indices and exact focus entry (`inf` or distance in mm). See `docs/en/prescription-import.md` for both examples.

## Outputs

Exit 0 writes the Project and prints `status` (`IMPORTED`), `project` (absolute path) and `next_command`. Exit 4 prints a JSON `error` on stderr. Inspect `error.problems` for the Engine's reason and source location.

A directory prints `counts`, `refusal_codes`, `warning_codes` and `refused`, and writes `import-index.csv` (`source,project,warnings`, imported only) and `import-report.json` (all sources, with warnings or refusal details). Exit 2 is `INCOMPLETE` when any source was refused. `warnings_available` false makes `warning_codes` and each `warnings` null. An empty CSV cell then means the reader did not report warnings.

`--audit`, also enabled by `--unknown-glass`, `--agf-map`, `--require-full-rims` or `--rx-focus`, adds `audit` to the reply or each imported report row. Check `reader` for warnings, materials and any unmodelled rims, `project_hash` for the whole Project and `identities` for per-state prescription hashes. A null report or hash is unavailable.

## Minimal example

```sh
os-optics-kit import-prescription objective.zmx --audit
os-optics project check objective.project.json
os-optics-kit import-prescription lens-library --out projects
```

## Limits

Reader support varies by Engine. A requested capability missing from the Engine gives `ENGINE_UNSUPPORTED`. Check ray arrivals separately, especially for wide fields with paraxial aiming.

## Version

0.3.0 (os-optics-kit 0.10.0) adds audit, material and rim options and the camera adapter. 0.2.0 adds directory import. 0.1.0 adds file import.
