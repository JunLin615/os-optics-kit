# Find a clipped ray and check the revised assembly

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/mechanical.md)

The chief ray passes through this baffle, yet 36 pupil samples hit its wall. Widen the bore, then move
the baffle toward the lens. The rays clear at both positions, but the screw heads limit travel.
`mechanical check` uses a verified optical run and a separate [OS Mech](https://github.com/JunLin615/os-mech)
process to measure the CAD solids. The optical result stays unchanged.

## Reproduce the example

Start in the directory containing current source checkouts of [Engine](https://github.com/JunLin615/os-optics),
[Kit](https://github.com/JunLin615/os-optics-kit) and [OS Mech with its hardware kit](https://github.com/JunLin615/os-mech/tree/main/kit).
Use CPython 3.11–3.14 and fresh output names. No catalog download, browser automation or global install is needed.
Run the checks individually. The narrow and travel cases deliberately exit 1.

### Linux

```sh
python3 -m venv .opt
python3 -m venv .mech
.opt/bin/python -m pip install ./os-optics ./os-optics-kit
.mech/bin/python -m pip install ./os-mech ./os-mech/kit
kit=.opt/bin/os-optics-kit
mech=.mech/bin/os-mech
"$kit" mechanical example demo
.mech/bin/os-mech-kit run demo/hardware_request.json
"$kit" mechanical check demo/run demo/before.json demo/scene.json --out chief --mech "$mech" --ray-index 0
"$kit" mechanical check demo/run demo/before.json demo/scene.json --out narrow --mech "$mech" --view --allow-export
"$kit" mechanical check demo/run demo/after.json demo/scene.json --out open --mech "$mech" --view --allow-export --compare narrow
"$kit" mechanical check demo/run demo/after.json demo/travel.json --out travel --mech "$mech"
```

### Windows x64 · PowerShell

```powershell
py -3.13 -m venv .opt
py -3.13 -m venv .mech
.\.opt\Scripts\python.exe -m pip install ./os-optics ./os-optics-kit
.\.mech\Scripts\python.exe -m pip install ./os-mech ./os-mech/kit
$kit = '.\.opt\Scripts\os-optics-kit.exe'
$mech = '.\.mech\Scripts\os-mech.exe'
& $kit mechanical example demo
& .\.mech\Scripts\os-mech-kit.exe run demo/hardware_request.json
& $kit mechanical check demo/run demo/before.json demo/scene.json --out chief --mech $mech --ray-index 0
& $kit mechanical check demo/run demo/before.json demo/scene.json --out narrow --mech $mech --view --allow-export
& $kit mechanical check demo/run demo/after.json demo/scene.json --out open --mech $mech --view --allow-export --compare narrow
& $kit mechanical check demo/run demo/after.json demo/travel.json --out travel --mech $mech
```

### Read the results

The example traces a 532 nm beam through a 20 mm plano-aspheric singlet. Each check writes
`report.json` in its own directory. Inspect `by_path`, `events`, `checks` and the independent `optical_status`.

| Directory | Bore radius / baffle position (mm) | Expected solid measurements | Exit |
| --- | --- | --- | --- |
| `chief` | 2.5 / 13 | Only `beam#0/0` tested, clear | 0 |
| `narrow` | 2.5 / 13 | 36 blocked by `baffle`, 61 clear | 1 |
| `open` | 5 / 13 | All 97 clear. Baffle gaps of 5 mm to the cell and 2 mm to each screw | 0 |
| `travel` | 5 / 10 | All 97 clear. About 5.4331 mm³ overlap with each of `bolt_L` and `bolt_R` | 1 |

Open **`open/index.html`** to compare matched views and measured results. Choose **Explore in 3D**
and select the baffle. In `narrow/report.json`, path `beam#0/96`, segment 2 runs through about
2.414756 mm of material, entering at (−1.034793, −3.861900, 33) and leaving at
(−0.965807, −3.604440, 35.4) in assembly world mm. Read each interval's `thickness_mm` along
the ray. The baffle itself is 2.4 mm thick along its axis.

Only `parts.iris.parameters.bore` changes between `before.json` and `after.json`. To try another
radius, edit a copy and repeat the same check with a new output directory. Keep the 0.5 mm
clearance requirement when exploring the joint limit. The motion checks bound both screw clearances
throughout the 18 → 13 mm stroke. At 18 → 10 mm the endpoint fails and the first contact remains
undetermined. Optical checks cover the selected end positions only.
The optional hardware command reproduces the nominal M3 design saved in `parts.M3`.
This fixture omits screw threads, edge breaks, guides and retention. It supplies no purchasing approval.

### Project a selected triangle onto the CAD face

Click a mechanical face in `narrow/view.html`. Save the **Display mesh pick** JSON as `pick.json`.
Run `os-optics-kit mechanical pick demo/before.json narrow pick.json --mech PATH` with the same Mech
executable. [OS Mech](https://github.com/JunLin615/os-mech/blob/main/docs/observation.md) regenerates
the observation at the saved pose and checks its identity. A unique interior projection gives `ok`
(exit 0), a world `point_mm` and an outward `normal`. An ambiguous edge or seam can return `unknown`
(exit 3). Read `reason` and select farther inside the face. Regenerate the view after any geometry,
pose or backend change.

## Use your own design

Run `os-optics project run project.json --out-dir RUN` for the desired configuration. Keep its
manifest and full `ray_data.json`. Prepare a trusted [OS Mech assembly](https://github.com/JunLin615/os-mech/blob/main/docs/kinematics.md)
in millimetres and a scene JSON file. Run
`os-optics-kit mechanical check RUN assembly.json scene.json --mech PATH --out evidence`.
This minimal scene works with the example assemblies.

```json
{
  "state": "nominal",
  "frame": {"origin": [0, 0, 20], "x": [0, 0, 1], "z": [0, 1, 0]},
  "roles": {"cell": "obstacle", "bolt_L": "obstacle", "bolt_R": "obstacle", "baffle": "obstacle"},
  "positions": {"baffle": 13}
}
```

- The run selects the optical configuration. `state` labels that condition. Retrace changed optics.
- `frame` maps DESIGN to assembly world. Give the world origin of DESIGN in mm and orthogonal unit
  axes `x` and `z`. The third axis is y = z × x. Here DESIGN +X points along world +Z.
  Keep optical vertices in DESIGN. Observation vertices already include world placement.
- Classify **every instance** once. Only `obstacle` blocks rays. Use `optical` or `reference` to
  exclude a solid from this query. There must be at least one obstacle.
- Optional `positions` sets absolute joint coordinates by instance ID in mm or degrees. Omitted joints
  use their declared values. Add `requirements` as the complete [assembly requirements](https://github.com/JunLin615/os-mech/blob/main/docs/motion.md)
  document for pair clearances or a prescribed path. A path check measures mechanical motion.
  Check optical paths anew at each relevant pose. Add `gauges` as a native [gauge request](https://github.com/JunLin615/os-mech/blob/main/docs/gauges.md)
  object containing its own `gauges` array for independent world fixtures. A lower bound differs from a measured gap.
- `--mech` accepts a trusted executable or the Python interpreter in its environment. Without it,
  Kit looks for `os-mech` on PATH. If unavailable install separately or continue with [optical-paths](optical-paths.md).
  `--timeout` defaults to 120 seconds per operation.
- Use `--view --allow-export` only with permission to export all geometry and evidence, including a
  comparison's earlier inputs. Keep sensitive data local. A supplier listing or interactive preview
  grants no standalone mesh rights. Without these flags Kit skips tessellation and HTML.

### Bind an Engine plan

For a saved plan, supply optional `bindings` with the whole revision and a one-to-one map of Mech
instance IDs to **placed item IDs**, even for repeated SKUs. This Python example assumes you have
loaded your scene and assembly as dictionaries and set `mech_path` to the trusted executable. Use your own item and instance IDs.

```python
import json
from pathlib import Path
from os_optics_kit.mechanical import check
from os_optics_kit.mechanical.bindings import plan_frames

plan = json.loads(Path("PLAN/plan.json").read_bytes())
frames = plan_frames(plan)
scene["frame"] = frames["frame"]
scene["bindings"] = {"plan": plan, "occurrences": {"ring_A": "mnt-1", "ring_B": "mnt-2"}}
report = check(Path("RUN"), assembly, scene, out=Path("evidence"), mech=mech_path)
print(report["status"], report["bindings"])
```

`frames["items"]["mnt-1"]` gives a world frame for a top-level part authored at that datum. For a child,
account for the parent and joint before comparing. Kit checks revision integrity, Project and configuration,
any bound validation record and posed frames. Inspect `bindings.run_binding`. Matching placements confer
no shape equivalence. Preserve the recorded plan status, including `INCOMPLETE`, and check any separate
composition with Engine's `assembly plan compose reopen`.

## Evidence and limits

- `report.json` records run, assembly, pose and query identities. Read `optical_status` separately.
  Mechanical `BLOCKED` or `FAIL` exits 1, `UNKNOWN` 3 and `CLEAR` 0. Failures can coexist with unresolved
  pairs. `not_run` leaves the corresponding fit or gauge checks open. Invalid inputs exit 4.
- `packet.json` holds the [finite paths](optical-paths.md), selection and exclusions. Join its
  `metadata.rays` to [`paths.json`](https://github.com/JunLin615/os-mech/blob/main/docs/probes.md)
  by path ID. Segments start at zero. Repeat `--ray-index` to select rays or use `--per-group N`
  to subsample. Summary recordings lack pupil samples. A clear sample establishes neither continuous
  clearance nor throughput. Densify the pupil near critical apertures and test relevant fields and wavelengths.
- `assembly.json` is the native **report**. Keep the input assembly separately. Inspect optional
  `gauges.json` and, with views, `observation.json` and `view.html`. Tessellation is for display only.
- For `--compare PREVIOUS_DIR`, keep the same run, state label, registered packet and roles. Use `--view` in both
  checks for visual comparison. Inspect `comparison.path_changes` and compare like requirements.
  Preserve both directories. Use a new output path outside the run for every check.
- Agents can read `os-optics-kit skills show mechanical` or install with
  `os-optics-kit skills install --dest SKILLS_DIR --only mechanical,optical-paths,optomechanical-assembly`.
