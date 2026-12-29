---
name: optical-paths
description: Export finite optical segments with parent branches, pupil samples, ordered hits, exclusions and evidence for an assembly probe.
version: 0.1.0
command: os-optics-kit optical-paths
requires: os-optics>=0.19,<0.20
kind: tool
---

# optical-paths

## When to use

- Check where a traced ray may meet hardware. Supply a separate packet for each optical state.
- Retain both output ports, grating orders, polarization paths and observations excluded by the selected train.
- For a verified run and a posed CAD assembly read `tools/mechanical.md` to measure and show clips.

## When not to use

- To estimate transmitted power or size a continuous beam. For a provisional absorbing tube use `tools/barrel.md`.

## Inputs

- `optical-paths INPUT --source ID --state STATE --frame JSON --out FILE`. The frame maps DESIGN mm to assembly
  world. Supply origin and perpendicular unit x and z. JSON arguments also accept `@FILE`.
- `ray_data.json` includes chief and recorded pupil rays. Branches inherit the matching parent's prefix unless
  `--branch-local`. Repeat `--ray-index` (0 chief), `--termination` or `--wavelength-nm` to select. A pupil
  sample stopped upstream does not inherit the chief's `DETECTED` termination. A departure incompatible with
  the next point by more than 0.0000001 mm excludes the path, including on an inherited leg.
- For a saved `trace_system_pupil` result, give `--observation-id` and `--expected-surfaces` (ordered JSON array
  of physical surface IDs). A counted ray can bypass the train. `--project FILE` adds a caller-attributed digest.
- For a Project, `--sequential @launch.json` takes `observation_id`, `wavelength_nm`, `origins_mm` and unit
  `directions` arrays, optionally `optical_axis` and `stop_surface_id`. The clipped trace selects survivors.
- For `simulation_result.json`, `--crossing-spans '{"exit":[-1,2]}'` projects sampled light crossings by signed
  normal offsets in mm. Establish straight propagation over that span first. The resolved plane axes are
  in DESIGN even for device attachments. Stop at an absorber. Each offset divided by `direction_n` must
  then be zero or negative.
- `--per-group N` limits eligible paths per source, line, termination, monitor and surface history. Default all.

## Outputs

- Exit 0 writes `os-mech/polyline-set/1` and prints coverage. Read `metadata.rays` by path ID, `excluded` for
  reasons and `coverage` for counts. Branch counts can exceed launch counts.
- Exit 4 for invalid input or `NO_OPTICAL_PATHS` (exclusions on stderr). No new packet.

## Minimal example

From a Kit checkout, with DESIGN matching assembly world.

```sh
os-optics project run cases/cylindrical-light-sheet/project.json --out-dir sheet-run
os-optics-kit optical-paths sheet-run/ray_data.json --source sheet-v1 --state nominal \
  --frame '{"origin":[0,0,0],"x":[1,0,0],"z":[0,0,1]}' \
  --expected-surfaces '["CYL/S1","CYL/S2"]' --observation-id nominal-focus --out sheet-paths.json
```

## Limits

Only the supplied finite segments are covered. Check summary recordings, rejected samples and gaps. Retrace
changed optics. Request dense or targeted pupil samples near a limiting opening. No convergence or assembly
verdict is made here.

## Version

0.1.0 adds the tool.
