---
name: optomechanical-assembly
description: Turn a confirmed optical Project into a shared breadboard plan, choose mounts and physical receivers, replan conflicts and verify the reopened assembly.
version: 0.1.0
command: none
requires: os-optics>=0.19,<0.20
kind: guide
---

# Optomechanical assembly

## When to use

- A bench needs supports, adjustment, actual receivers or a mechanical Viewer. For a bench-bound design,
  plan endpoints early with `guides/optomechanical-assembly/receivers.md`.
- Check `os-optics assembly plan compose --help` for `list`, `solve`, `reopen` and `optimize`.
  If missing, install from [Engine source](https://github.com/JunLin615/os-optics) with
  `python -m pip install "os-optics @ git+https://github.com/JunLin615/os-optics.git@main"`.

## When not to use

- Stop at simulation and receiver requirements if the user has yet to request assembly.
  Use `tools/cad.md` for CAD import and `tools/measurements.md` for acquired data.

## Inputs

Keep the confirmed Project, its matching complete run and catalog versions. For multiple configurations
choose one configuration's Project and run. Lock optical SKUs, relative poses, beam directions and focal
planes. Record allowed changes to board, global transform, hardware and any supplied or assumed parts.

For every source, optic, iris and receiving endpoint record the required function, placement, support,
adjustment and unknown dimensions. Plan the least flexible footprints first, including the source
housing, receiver travel and nearby clamps. Preserve access to adjusters.
`--beam-height-mm` sets the height of design z = 0. `--max-board-size-mm X Y` is only a cap.
For a specific board and frame see `guides/optomechanical-assembly/board.md`.

## Outputs

The default summary of a saved plan lists `support_search.instances` only for catalog optics left as
`ANCHOR`. `derive --json` and `show --json` return the full revision without this hint.
Use `show PLAN --items` to inspect `design_instance_id`, `mounting` and any `chain`. For missing
supports or upgrades use `guides/optomechanical-assembly/replan.md`.
Keep the whole plan, requests and separate composition snapshot. Verify the pair and report unresolved
requirements with `guides/optomechanical-assembly/verification.md`.

## Minimal example

Use fresh paths. Skip sync offline. Check each result separately. Composition needs matching
optical, mechanical and assembly catalogs, a catalog board, no base errors and a passing layout check.

```sh
os-optics catalog sync
os-optics catalog verify --deep
os-optics catalog mechanical list
os-optics assembly plan derive project.json --run RUN --out PLAN
os-optics assembly plan show PLAN --items
os-optics assembly plan check PLAN --run RUN --json
os-optics assembly plan compose list --plan PLAN
```

## Limits

For derive/show/check, 0 means ready, possibly with warnings. 1 reports errors and 2 means `INCOMPLETE`.
Both can leave useful output. A successful composition solve exits 0 with `INCOMPLETE` status
and `physical_fit: UNVERIFIED`. It supplies no purchase BOM.
Inspect diagnostics for 64 (usage or I/O), 65 (refused input or operation),
66 (inconsistent plan) or 70 (internal error). Never reuse an earlier result after a failed request.

The agent chooses among permitted options. The Engine screens only the submitted geometry and constraints.
A fixed support leaves any requested mirror tip/tilt, coaxial rotation or focus adjustment open.

## Version

0.1.0 (os-optics-kit unreleased) introduces board planning and verification.
