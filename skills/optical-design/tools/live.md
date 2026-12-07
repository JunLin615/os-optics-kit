---
name: live
description: Run a Project with a live progress feed for a person watching `view --live`, or start a demo broadcast of real lens runs by several seats.
version: 0.2.0
command: os-optics-kit live
requires: os-optics>=0.15,<0.16
kind: tool
---

# live

## When to use

- A person watches the work in `os-optics-kit view P.json --live` and wants to see a run as it computes.
- Several agents or workers run Projects at once: give each its seat (`--agent`, or `OS_OPTICS_KIT_LIVE_AGENT` in
  its environment) so the page shows who works on what.
- Showing the kit: `live demo` broadcasts five lens cases run at once by seats A1-A3.

## When not to use

- Nobody watches: run `os-optics project run` as usual; `live` adds nothing to the result.
- Reading a result: use `summary RUN`.

## Inputs

```text
os-optics-kit live run P.json --out-dir RUN [--channel DIR] [--stream-id ID] [--label TEXT] [--agent NAME]
                        [--project-name TEXT] [-- ENGINE ARGS]
os-optics-kit live demo [--dest DIR] [--lenses 5 | --case NAME ... | --project P.json] [--seats 3]
                        [--max-heavy 4] [--rounds 2] [--port 0] [--no-open]
```

`live run` runs `os-optics project run P.json --out-dir RUN --progress json` and copies the progress records to
the channel, a folder outside `RUN` (default: one per Project folder in the user's cache folder). Arguments
after `--` go to the Engine. Each `--stream-id` is one tab (a workstream, `--label`); a repeated id is the next
attempt in that tab. `--agent` names the seat (default `$OS_OPTICS_KIT_LIVE_AGENT`), `--project-name` the design
(default: the Project's folder or file name). Names: 1-48 printable characters (defaults are shortened). An edit record `P.changes.json` beside the Project (from `edit`)
names what changed.

## Outputs

`live run`: the stdout, run directory and exit code of `os-optics project run`; no progress is printed. `live demo`:
one JSON record when the page is ready (URL, seats, streams) and one when the runs have ended; it serves until
Ctrl-C.
Exit 4 on refused input (JSON error on stderr), 130 on Ctrl-C.

## Minimal example

```sh
os-optics-kit view project.json --live
os-optics-kit live run project.json --out-dir run --agent A1
os-optics-kit live demo --max-heavy 2
```

## Limits

The feed is coarse Engine progress (phases and counts), never rays. A closed or slow page never slows the run.
Each concurrent long run (Sonnar, MWIR imager, aspheric lens) needs about 1.2 GB of memory and one CPU core.

## Version

0.2.0: seats and design names (`--agent`, `--project-name`); `live demo` runs five lens cases by three seats.
0.1.0: first version, verified with os-optics 0.15.0.
