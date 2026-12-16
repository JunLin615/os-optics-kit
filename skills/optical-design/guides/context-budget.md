---
name: context-budget
description: Keep a design session's context small on any host: which files never to print, how to read results compactly, scripts that print one JSON line, studies with summary ray data, and rerunning before quoting a number.
version: 0.1.0
command: none
requires: none
kind: guide
---

# context-budget

## When to use

- Every session that runs the engine or the kit: read this before the first run.
- A command, script or file read would print more than a few kB.

## When not to use

- The user asks for a raw file itself: write it to the workspace and give its path; show its content only as far as
  they ask, in bounded parts.
- Reading one target: `tools/summary.md` and `os-optics results targets RUN` answer directly.

## Inputs

Rules, not a command. They keep the context small; an explicit user decision (a method, a stage, a file to show)
wins over them:

1. **Never print** `ray_data.json`, `simulation_result.json`, `optical_scene.*`, `.glb`, exported files, CSVs,
   `summary --details` ledgers or base64. Read them through `os-optics-kit summary RUN`,
   `os-optics results describe RUN`, `os-optics results targets RUN` or a JSON pointer into the file.
2. **A few kB per command.** Bulk data goes to `results/` or the study folder; a script lives in `scripts/` and
   prints one compact JSON line (status, key numbers, paths). Use `head`-style limits when listing.
3. **Studies, not loops.** Run grids and searches with `sweep`, `study`, `sensitivity`, `tolerance` or `optimize`
   (`--ray-data summary` where offered). Never hand-roll a loop of runs or a ray tracer.
4. **Edit by ID.** Find values with `os-optics-kit edit P.json --describe --ids ID`; change them with an edit file
   (`set_value`, `set_optical_model_value`). Never paste a whole Project into the conversation.
5. **Fresh before quoted.** After any edit, rerun (`os-optics project run`) and read the new run before quoting a
   number; an older run is `HISTORICAL`.
6. **Record milestones** in the design tree and cite the node id: `workflows/design-tree.md`.

## Outputs

Short command output, files on disk, and results quoted with their run or node id.

## Minimal example

```sh
mkdir -p results
os-optics project run P.json --out-dir run > results/run.json
os-optics-kit summary run
os-optics-kit edit P.json --describe --ids L1
os-optics-kit sweep studies/sweep.json --base P.json --out results/sweep --ray-data summary
```

## Limits

- A summary can omit detail: open the specific result with `os-optics results ... RUN` when a decision needs it.
- Rules for the host itself (output spill, tool timeouts) belong to the workspace starter, not this skill.

## Version

0.1.0: first version.
