---
name: live
description: Run a Project with a live progress feed for a person watching `view --live`, as a version of a design case, or start a demo broadcast of real lens runs.
version: 0.3.0
command: os-optics-kit live
requires: os-optics>=0.15,<0.16
kind: tool
---

# live

## When to use

- A person watches runs compute in `os-optics-kit view P.json --live`.
- You revise one or several designs: each design is one `--case` (one tab) whose runs form a version tree.

## When not to use

- Nobody watches: run `os-optics project run`; `live` adds nothing.
- Reading a result: use `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN --case ID [--case-title TEXT] [--label TEXT] [--agent NAME]
    [--parent VERSION | --parent-project FILE | --root] [--version ID] [--keep-current] [--channel DIR] [-- ENGINE ARGS]
os-optics-kit live case list|show CASE|current CASE VERSION [--channel DIR | --project P.json]
os-optics-kit live demo [--lenses 5 | --case NAME ...] [--max-heavy 4] [--no-open] [--exit-when-done]
```

`live run` is `os-optics project run --progress json` copying progress to the channel (default: one per
Project folder in the user's cache; `$OS_OPTICS_KIT_LIVE_CHANNEL` replaces it). Keep `--case` for every revision
of a design, whatever the file name. Same content as a version: a retry. Parent: declared, else
the `edit` record beside P, else the case's current version. A run makes its version current (not with
`--keep-current`): name `--parent` for parallel branches. `--agent` (default `$OS_OPTICS_KIT_LIVE_AGENT`),
`--case-title`, `--label`: 1-48 printable characters.

## Outputs

`live run`: stdout, run directory and exit code of `os-optics project run`; on stderr one line
`{"live":{"case","version","number","parent","parent_basis","attempt","created","channel"}}`. Exit 4 before the
run on `PARENT_NOT_FOUND`, `VERSION_CONFLICT`, `PARENT_IS_SELF`, `VERSION_ID_INVALID`; warning `PARENT_MISMATCH`
when a retry declares another parent. `live case`: one JSON document (`list`: cases with `archived`; `show`:
versions, attempts with status and `result`, a `tree`). `live demo`: JSON lines `READY` (URL, cases, seats) and
`RUNS_ENDED` (runs per case), then serves until Ctrl-C (not with `--exit-when-done`); exit 0, 4 refused input, 130
Ctrl-C.

## Minimal example

```sh
os-optics-kit view d1.json --live
os-optics-kit live run d1.json --out-dir r1 --case doublet --agent A1
os-optics-kit edit d1.json --edits e.json --out d2.json
os-optics-kit live run d2.json --out-dir r2 --case doublet
os-optics-kit live run d1.json --out-dir r3 --case doublet --keep-current
os-optics-kit live run d3.json --out-dir r4 --case doublet --parent v1 --keep-current &
os-optics-kit live run d4.json --out-dir r5 --case doublet --parent-project d2.json --keep-current &
os-optics-kit live run m.json --out-dir m --case mwir &
wait
os-optics-kit live case show doublet --project d1.json
```

`d2.json` is `v2` (parent `v1`), `r3` attempt 3 of `v1`; then branches `d3`, `d4` (new edits, parents `v1`, `v2`)
and case `mwir` compute at once; `v2` stays current. `live case list`: every case.

## Limits

Coarse Engine progress, never rays. A closed page never slows a run; an unwritable channel only warns. A long demo
run needs about 1.2 GB and one CPU core.

## Version

0.3.0: design cases and version trees (`--case`, `--parent`, `live case`); `--stream-id`, `--project-name` are aliases.
0.2.0: seats and design names (`--agent`, `--project-name`); `live demo` runs five lens cases by three seats.
0.1.0: first version, verified with os-optics 0.15.0.
