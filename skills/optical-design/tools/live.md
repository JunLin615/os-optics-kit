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

- A person watches `os-optics-kit view P.json --live` and wants to see runs as they compute.
- You revise one or several designs: each design is one `--case` (one tab) whose runs form a version tree.

## When not to use

- Nobody watches: run `os-optics project run`; `live` adds nothing to the result.
- Reading a result: use `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN --case ID [--case-title TEXT] [--label TEXT] [--agent NAME]
    [--parent VERSION | --parent-project FILE | --root] [--version ID] [--keep-current] [--channel DIR] [-- ENGINE ARGS]
os-optics-kit live case list|show CASE|current CASE VERSION [--channel DIR | --project P.json]
os-optics-kit live demo [--lenses 5 | --case NAME ...] [--max-heavy 4] [--no-open]
```

`live run` runs `os-optics project run P.json --out-dir RUN --progress json` and copies progress to the channel
(default: one per Project folder in the user's cache; `$OS_OPTICS_KIT_LIVE_CHANNEL` replaces it). Keep `--case` for
every revision of a design, whatever the file name. Same content as a version = a retry (new attempt). Parent: the
declared one, else the edit record beside P (from `edit`), else the case's current version. Running moves the
current version (not with `--keep-current`), so name `--parent` when branches run in parallel. `--agent` (default
`$OS_OPTICS_KIT_LIVE_AGENT`), `--case-title`, `--label`: 1-48 printable characters.

## Outputs

`live run`: stdout, run directory and exit code of `os-optics project run`; on stderr one line
`{"live":{"case","version","number","parent","parent_basis","attempt","created","channel"}}`. Exit 4 before the
run on `PARENT_NOT_FOUND`, `VERSION_CONFLICT`, `PARENT_IS_SELF`; warning `PARENT_MISMATCH` when a retry declares
another parent. `live case`: one JSON document (`show`: versions, attempts with status and `result`, a `tree`).

## Minimal example

```sh
os-optics-kit view d1.json --live
os-optics-kit live run d1.json --out-dir r1 --case doublet --agent A1
os-optics-kit edit d1.json --edits e.json --out d2.json
os-optics-kit live run d2.json --out-dir r2 --case doublet --agent A1
os-optics-kit live run d1.json --out-dir r3 --case doublet --keep-current
os-optics-kit live case show doublet --project d1.json
```

`d2.json` is `v2` (parent `v1`); the last run is attempt 3 of `v1`, and `v2` stays current.

## Limits

Coarse Engine progress, never rays. A closed page never slows a run; an unwritable channel only warns. Each long
demo run needs about 1.2 GB and one CPU core.

## Version

0.3.0: design cases and version trees (`--case`, `--parent`, `live case`); `--stream-id`, `--project-name` remain aliases.
0.2.0: seats and design names (`--agent`, `--project-name`); `live demo` runs five lens cases by three seats.
0.1.0: first version, verified with os-optics 0.15.0.
