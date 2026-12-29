---
name: mechanical
description: Use OS Mech to locate clips and check posed assembly fit against CAD solids. Compare two bores in 3D. 光机装配、挡光、干涉与间隙。
version: 0.1.0
command: os-optics-kit mechanical
requires: os-optics>=0.19,<0.20; os-mech
kind: tool
---

# Check rays against solids

## When to use

Find a baffle that clears the chief ray but clips pupil samples. Check the revised bore and verify clearances
at each requested pose. Use a trusted [OS Mech](https://github.com/JunLin615/os-mech) CLI in a separate
environment. The [worked example](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/mechanical.md)
includes setup and Windows commands.

## When not to use

For optical power run the Engine. For fixture selection read `guides/optomechanical-assembly.md`.
To export only the finite segments, including other evidence sources, read `tools/optical-paths.md`.

## Inputs

- `mechanical check RUN ASSEMBLY SCENE --out DIR`. Keep the verified run with `ray_data.json` and supply
  an explicit `os-mech/assembly/1` file. Use a new directory. Pass `--mech PATH` for an off-PATH executable.
- Scene JSON has `state`, `frame` (DESIGN → world mm, `origin`, unit perpendicular `x` and `z`, y = z × x)
  and `roles` for every instance. Only `obstacle` blocks rays. Classify each `optical` or `reference` too.
  Optional `positions` maps joints to absolute mm or degrees. Supply native `requirements` or `gauges` for fit.
  Optional `bindings` maps `occurrences` by Mech instance ID to item ID in the supplied `plan` revision.
- Use `--view --allow-export` only with rights to export geometry and evidence. Keep private inputs local.
  Use `--compare DIR` with a prior check on the same run, state, packet and roles. Request views for both to compare in 3D.

## Outputs

- Read `report.json`. Mechanical CLEAR exits 0, BLOCKED or FAIL 1, UNKNOWN 3, errors 4.
  Retain the independent optical status. Inspect all failed and unresolved checks.
- Join `paths.json` events by path ID to `packet.json` metadata. Report instance, segment, entry, exit and
  material thickness where known. Read exclusions and sampling coverage. Check `assembly.json` separately.
  With views, open `index.html`.
- Click a mechanical face. Save its Display mesh pick JSON. Run
  `mechanical pick ASSEMBLY DIR pick.json` with the original assembly and check directory. Keep an
  `unknown` result (exit 3) unresolved. Only `ok` (exit 0) gives a CAD surface point and normal.

## Minimal example

With `os-mech` on PATH. The first check intentionally exits 1.

```sh
os-optics-kit mechanical example demo
os-optics-kit mechanical check demo/run demo/before.json demo/scene.json --out narrow --view --allow-export
os-optics-kit mechanical check demo/run demo/after.json demo/scene.json --out open --view --allow-export --compare narrow
```

## Limits

Check beyond `--ray-index 0` (chief). `--per-group N` subsamples. Clear means only the tested finite
paths at this pose. Check travel separately. Retrace changed optics. Display meshes never prove clearance.
Preserve plan status, unknowns and purchasing restrictions.

## Version

0.1.0 (os-optics-kit unreleased) adds posed solid checks and comparison.
