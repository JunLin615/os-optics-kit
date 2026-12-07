---
name: live
description: Run a Project with a live progress feed for a person watching `view --live`, or start a demo broadcast of concurrent real runs of a lens case.
version: 0.1.0
command: os-optics-kit live
requires: os-optics>=0.15,<0.16
kind: tool
---

# live

## When to use

- A person watches the work in `os-optics-kit view P.json --live` and wants to see a run as it computes.
- Showing the kit: `live demo` broadcasts concurrent, edited real runs of the Sonnar case.

## When not to use

- Nobody watches: run `os-optics project run` as usual; `live` adds nothing to the result.
- Reading a result: use `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN [--channel DIR] [--stream-id ID] [--label TEXT] [-- ENGINE ARGS]
os-optics-kit live demo [--dest DIR] [--streams 3] [--rounds 2] [--project P.json] [--port 0] [--no-open]
```

`live run` runs `os-optics project run P.json --out-dir RUN --progress json` and copies the progress records to
the channel, a folder outside `RUN` (default: one per Project folder in the system temporary folder). Arguments
after `--` go to the Engine. Each `--stream-id` is one tab; a repeated id is the next attempt in that tab. An edit
record `P.changes.json` beside the Project (from `edit`) names what changed.

## Outputs

`live run`: the stdout, run directory and exit code of `os-optics project run`; no progress is printed. `live demo`:
one JSON record when the page is ready (URL, streams) and one when the runs have ended; it serves until Ctrl-C.
Exit 4 on refused input (JSON error on stderr), 130 on Ctrl-C.

## Minimal example

```sh
os-optics-kit view project.json --live
os-optics-kit live run project.json --out-dir run
os-optics-kit live demo --streams 2
```

## Limits

The feed is coarse Engine progress (phases and counts), never rays. A closed or slow page never slows the run.
Each concurrent Sonnar run needs about 1.2 GB of memory.

## Version

0.1.0: first version, verified with os-optics 0.15.0.
