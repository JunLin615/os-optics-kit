---
name: import-prescription
description: Import .zmx, .seq, .len, generative_optical_design or five-line camera JSON as native Projects. Audit optical identity, materials and rims.
version: 0.4.0
command: os-optics-kit import-prescription
requires: os-optics>=0.19,<0.20
kind: tool
---

# import-prescription

## When to use

Start from a sequential prescription file or directory. Import camera JSON one file at a time.

## When not to use

Open a native Project with `os-optics-kit edit PROJECT --describe` or `os-optics-kit view PROJECT`. For a CSV surface table use the Engine's `os-optics project import-prescription --help`.

## Inputs

`--out FILE` defaults to `<stem>.project.json` beside the source. `--overwrite` replaces an existing file after a successful import. A directory uses `--out DIR` (default `<directory>-projects` beside it). Each .zmx, .seq and .len becomes `<stem>.project.json`. A name clash refuses the second source with `TARGET_NAME_CLASH`.

`--catalog FILE` selects a public catalog JSON. `--unknown-glass refuse` stops on a missing grade. Alternatively `--agf-map FILE` selects local AGF files by digest, grade and catalog tag, allowing only explicit substitutions. `--require-full-rims` refuses a change to the mechanical outline. `--rx-focus KEY` selects a five-line camera JSON focus entry (`inf` or distance in mm).

Use `--format generative-optical-design` for spherical camera JSON with d/F/C glass indices. Keep source dimensions or set a uniform `--scale`. Set the physical `--stop-radius-mm` in source mm before scaling, or review the paraxial estimate. Never substitute the entrance pupil radius. See `docs/en/prescription-import.md`.

## Outputs

Exit 0 writes the Project and prints `status` (`IMPORTED`), `project` (absolute path) and `next_command`. Exit 4 prints a JSON `error` on stderr. Inspect `error.problems` for the Engine's reason and source location.

A directory prints `counts`, `refusal_codes`, `warning_codes` and `refused`, and writes `import-index.csv` (`source,project,warnings`, imported only) and `import-report.json` (all sources, with warnings or refusal details). Exit 2 is `INCOMPLETE` when any source was refused. `warnings_available` false makes `warning_codes` and each `warnings` null. An empty CSV cell then means the reader did not report warnings.

`--audit`, also enabled by `--unknown-glass`, `--agf-map`, `--require-full-rims`, `--rx-focus` or `--format`, adds `audit` to the reply or each imported report row. Check `reader` for warnings, materials and any unmodelled rims, `project_hash` for the whole Project and `identities` for per-state prescription hashes. A null report or hash is unavailable. Check `audit.reader.generative` for source dimensions, scale, materials, stop, apertures and d-line paraxial focus. Rounded clear radii can change clipping. Kit skips upstream scoring and refocus.

## Minimal example

```sh
os-optics-kit import-prescription objective.zmx --audit
os-optics project check objective.project.json
os-optics-kit import-prescription lens-library --out projects
os-optics-kit import-prescription lens.json --format generative-optical-design
```

## Limits

A missing Engine capability gives `ENGINE_UNSUPPORTED`. Check ray arrivals separately, especially for wide fields with paraxial aiming.

## Version

0.4.0 adds spherical generative_optical_design JSON. 0.3.0 (os-optics-kit 0.10.0) adds audit, material and rim options and five-line cameras. 0.2.0 adds directory import. 0.1.0 adds file import.
