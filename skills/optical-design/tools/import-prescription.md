---
name: import-prescription
description: Convert sequential .zmx, .seq or .len prescriptions (one file, or a directory of them) to native Projects, with an index table and a per-source report, and inspect or trace them with OS Optics.
version: 0.2.0
command: os-optics-kit import-prescription
requires: os-optics>=0.16,<0.17
kind: tool
---

# import-prescription

## When to use

Start from sequential text prescriptions (`.zmx`, `.seq` or `.len`) and continue with native Project tools. Give a
directory when there are many of them and the batch is worth finishing for the ones that import.

## When not to use

Open an existing Project directly with `os-optics-kit edit PROJECT --describe` or `os-optics-kit view PROJECT`. For a CSV surface table use the Engine's `os-optics project import-prescription --help`.

## Inputs

Give the source path, a file or a directory. If a glass is unresolved in the active catalog, use `--catalog FILE` with an OS Optics public catalog JSON containing the specified material. `--out FILE` selects the Project destination. The default is `<stem>.project.json` alongside the source. Use `--overwrite` to replace an earlier output after a successful import.

For a directory, `--out DIR` is the output directory (default: `<directory>-projects` beside it), and every `.zmx`, `.seq` and `.len` in it is imported as `<stem>.project.json`. A refused source does not stop the batch; two sources with one Project name (`a.zmx` and `a.seq`; `A.seq` and `a.zmx` where the output file system ignores case) give the second `TARGET_NAME_CLASH`.

## Outputs

Exit 0 writes the native Project and prints `status` (`IMPORTED`), `project` (absolute path) and `next_command` (an argument array for checking it). Exit 4 prints a JSON `error` on stderr. For a prescription refusal, inspect `error.problems` for the Engine's reason and source location when available.

A directory prints `counts` (sources, imported, refused), `refusal_codes` (how many sources each reader code refused), `warning_codes` (how many imported sources each reader code was opened with a warning about) and `refused` with each refusal's code. It writes `import-index.csv` (`source,project,warnings`, imported sources only: the join between a source and the Project it became, plus the reader's codes for what it had to read differently) and `import-report.json` (every source with its status, a refused source's code and problems, and an imported source's `warnings`). Exit 0 is `IMPORTED`, exit 2 is `INCOMPLETE`: some sources were refused and their reasons are in the report. An imported source with `warnings` needs a look at the Project, not a re-import. `warnings_available` false (a reader without `report=`, as on Engine main) makes `warning_codes` and each `warnings` null: an empty CSV cell then means not reported, not none.

## Minimal example

```sh
os-optics-kit import-prescription objective.zmx
os-optics project check objective.project.json
os-optics-kit import-prescription lens-library --out projects
```

## Limits

Supported surface types, materials and file records depend on the Engine reader. Review the imported Project's source and observation definitions before using the simulation for a design decision.

## Version

0.2.0 adds the directory batch with its index and report. 0.1.0 adds prescription file import.
