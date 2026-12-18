---
name: live
description: Run a Project as a version of a design case with a live feed for a person watching `view --live`, or start a demo broadcast of real lens runs.
version: 0.5.0
command: os-optics-kit live
requires: os-optics>=0.17,<0.18
kind: tool
---

# live

## When to use

- Someone watches `os-optics-kit view P.json --live`.
- You revise one or several designs: each design is one `--case` (one tab) whose runs form a version tree.

## When not to use

- No one watches: `os-optics project run`.
- Reading a result: `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN --case ID [--case-title TEXT] [--label TEXT] [--agent NAME] [--session ID]
    [--parent VERSION | --parent-project FILE | --root] [--version ID] [--keep-current] [--channel DIR] [-- ENGINE ARGS]
os-optics-kit live case list|show CASE|current CASE VERSION [--channel DIR | --project P.json]
os-optics-kit live demo [--lenses 5 | --case NAME ...] [--max-heavy 4] [--no-open] [--exit-when-done]
```

`live run` is `os-optics project run --progress json` feeding a channel (`tools/view.md`). Keep `--case` across
a design's revisions and file names; a new design gets a new case. Same content: a retry. Parent: declared, else
the base of the `edit` record beside P, else the current version. A run makes its version current (not with
`--keep-current`): name `--parent` for parallel branches.
`--agent` (default `$OS_OPTICS_KIT_LIVE_AGENT`), `--case-title`, `--label`: 1-48 printable characters.
`--session` (default `$OS_OPTICS_KIT_LIVE_SESSION`, `$DSH_OSO_ROOT_SESSION_ID`, `$DSH_SESSION_ID`): the publishing
conversation.

## Outputs

`live run`: stdout, run directory and exit code of `os-optics project run` on a copy of the registered bytes
(removed after). A finished run also becomes a node: `tools/node/runs.md`. stderr: `{"live":{"case","version","number","parent",
"parent_basis","attempt","created","registered_bases","channel","session"}}`. Exit 4 before the run: `PARENT_NOT_FOUND`,
`VERSION_CONFLICT`, `PARENT_IS_SELF`, `VERSION_ID_INVALID`, `SESSION_INVALID`, `RUN_DIR_BUSY`,
`BASE_NOT_REGISTERED` (the edit's base is no version: give `--parent`, `--parent-project` or
`--root`). Warnings: `PARENT_MISMATCH`; `BASE_REGISTERED` (the base file
made a version); `LIVE_INPUT_UNPINNED` (no copy); `LIVE_INPUT_CHANGED` (other content ran: no result);
`CURRENT_FROM_OTHER_SESSION` (another conversation's parent).
`live case`: one JSON document (`show`: versions, attempts with status, `result` `recorded|replaced|other-input|none`,
a `tree`). `live demo`: JSON lines `READY`, `RUNS_ENDED`; serves until Ctrl-C (exit 130) unless
`--exit-when-done` (0); 4 on refused input.

## Minimal example

```sh
os-optics-kit view d1.json --live
os-optics-kit live run d1.json --out-dir r1 --case doublet
os-optics-kit edit d1.json --edits e.json --out d2.json
os-optics-kit live run d2.json --out-dir r2 --case doublet
os-optics-kit live run d1.json --out-dir r3 --case doublet --keep-current
os-optics-kit live run d3.json --out-dir r4 --case doublet --parent v1 --keep-current &
os-optics-kit live run m.json --out-dir m --case mwir &
wait
os-optics-kit live case show doublet --project d1.json
```

`d2.json` is `v2` (parent `v1`), `r3` attempt 3 of `v1`; branch `d3` (parent `v1`) and case `mwir` run at
once; `v2` stays current.

## Limits

Coarse progress, never rays. A closed page never slows a run; an unwritable channel only warns.

## Version

0.5.0: run nodes. 0.4.0: `--session`. 0.3.0: `--case`, `--parent`, `live case`.
0.2.0: seats (`--agent`), `live demo`. 0.1.0: first version.
