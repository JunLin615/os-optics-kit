---
name: live
description: Run a Project as a version of a design case with a live feed for a person watching `view --live`, or start a demo broadcast of real lens runs.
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

- Nobody watches: run `os-optics project run`.
- Reading a result: use `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN --case ID [--case-title TEXT] [--label TEXT] [--agent NAME]
    [--parent VERSION | --parent-project FILE | --root] [--version ID] [--keep-current] [--channel DIR] [-- ENGINE ARGS]
os-optics-kit live case list|show CASE|current CASE VERSION [--channel DIR | --project P.json]
os-optics-kit live demo [--lenses 5 | --case NAME ...] [--max-heavy 4] [--no-open] [--exit-when-done]
```

`live run` is `os-optics project run --progress json` copying progress to a channel (one per Project folder, or
`$OS_OPTICS_KIT_LIVE_CHANNEL`). Keep `--case` across a design's revisions, whatever the file name. Same content as
a version: a retry. Parent: declared, else the version the `edit` record beside P started from, else the current
version. A run makes its version current (not with `--keep-current`): name `--parent` for parallel branches.
`--agent` defaults to `$OS_OPTICS_KIT_LIVE_AGENT`.

## Outputs

`live run`: stdout, run directory and exit code of `os-optics project run` on a copy of the registered bytes
(`.NAME.live-HEX.json` beside P, removed after). stderr: `{"live":{"case","version","number","parent",
"parent_basis","attempt","created","registered_bases","channel"}}`. Exit 4 before the run: `PARENT_NOT_FOUND`,
`VERSION_CONFLICT`, `PARENT_IS_SELF`, `VERSION_ID_INVALID`, `RUN_DIR_BUSY` (`--out-dir` in live use),
`BASE_NOT_REGISTERED` (the edit's base is no version and its file changed: give `--parent`, `--parent-project` or
`--root`). Warnings: `PARENT_MISMATCH`; `BASE_REGISTERED` (the base file made a version: `registered_as` `base`,
parent maybe `unknown`); `LIVE_INPUT_UNPINNED` (no copy); `LIVE_INPUT_CHANGED` (other content ran: no result).
`live case`: one JSON document (`show`: versions, attempts with status, `result` `recorded|replaced|other-input|none`,
a `tree`). `live demo`: JSON lines `READY` (URL), `RUNS_ENDED`; serves until Ctrl-C unless `--exit-when-done`.

## Minimal example

```sh
os-optics-kit view d1.json --live
os-optics-kit live run d1.json --out-dir r1 --case doublet
os-optics-kit edit d1.json --edits e.json --out d2.json
os-optics-kit live run d2.json --out-dir r2 --case doublet
os-optics-kit live run d1.json --out-dir r3 --case doublet --keep-current
os-optics-kit live run d3.json --out-dir r4 --case doublet --parent v1 --keep-current &
os-optics-kit live run d4.json --out-dir r5 --case doublet --parent-project d2.json --keep-current &
os-optics-kit live run m.json --out-dir m --case mwir &
wait
os-optics-kit live case show doublet --project d1.json
```

`d2.json` is `v2` (parent `v1`), `r3` attempt 3 of `v1`; branches `d3`, `d4` (parents `v1`, `v2`) and case `mwir`
run at once; `v2` stays current.

## Limits

Coarse Engine progress, never rays. A closed page never slows a run; an unwritable channel only warns.

## Version

0.3.0: design cases with version trees (`--case`, `--parent`, `live case`).
0.2.0: seats (`--agent`) and `live demo`.
0.1.0: first version, verified with os-optics 0.15.0.
