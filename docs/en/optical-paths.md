# From optical rays to assembly probes

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/optical-paths.md)

Use `optical-paths` to ask which recorded light paths intersect a housing, lip or baffle at a particular setting.
Export one packet per optical state. A narrow aperture can pass a chief ray and obstruct marginal rays. Recheck
near the limiting opening with denser pupil samples, including the relevant field angles and wavelengths.

For a saved Engine run and CAD assembly, [check the solids and inspect the clips in 3D](mechanical.md).

## A light sheet

From a Kit checkout, choose a fresh run directory. This example assumes the assembly and DESIGN axes coincide.

```sh
os-optics project run cases/cylindrical-light-sheet/project.json --out-dir sheet-run
os-optics-kit optical-paths sheet-run/ray_data.json --source sheet-v1 --state nominal \
  --frame '{"origin":[0,0,0],"x":[1,0,0],"z":[0,0,1]}' \
  --expected-surfaces '["CYL/S1","CYL/S2"]' --observation-id nominal-focus --out sheet-paths.json
```

The CLI prints a compact receipt. The output file is the packet. The same inputs give the same Python result.

```python
import json
from pathlib import Path
from os_optics_kit.optical_paths import optical_paths

frame = {"origin": [0, 0, 0], "x": [1, 0, 0], "z": [0, 0, 1]}
rays = json.loads(Path("sheet-run/ray_data.json").read_bytes())
packet = optical_paths(rays, source="sheet-v1", state="nominal", frame=frame,
                       expected_surfaces=["CYL/S1", "CYL/S2"], observation_id="nominal-focus")
assert packet == json.loads(Path("sheet-paths.json").read_bytes())
print(packet["metadata"]["coverage"]["delivered"])
```

In this example the Kit exports 97 paths, one chief and 96 pupil samples. The packet carries the right-handed
frame from DESIGN millimetres to assembly world. `origin` is in world mm. Unit vectors `x` and `z` are perpendicular
and `y = z × x`. Vertices stay in DESIGN coordinates. Apply the map once, at the mechanical probe.

With OS Mech installed separately, provide the matching assembly and a JSON map from **every instance ID** to
`obstacle`, `optical` or `reference`. Only obstacles undergo blocking checks. For example, a model containing
only a housing and a lens could use `{"housing":"obstacle","CYL":"optical"}`. Run
`os-mech paths ASSEMBLY PACKET --roles ROLES [--position NAME=NUMBER] [--out FILE]`, replacing
`PACKET` with `sheet-paths.json` and selecting the matching mechanical pose. The Kit does not import OS Mech.

## Choose the native evidence

All choices take `source` (evidence ID), `state` (optical configuration) and `frame`. JSON options accept inline
JSON or `@FILE`. For a saved result, `project=...` or `--project FILE` also records the Project supplied by the
caller. This attribution does not verify that the saved run is current. Verify run integrity before exporting.

| Input | Selection and evidence |
| --- | --- |
| Full or summary `ray_data.json` | `ray_indices=[0]` selects chiefs. Positive indices select pupil rays. Summary files have chiefs only. `pupil_sampling` records declared and available counts. A pupil ray can stop before its chief. Its `end`, `end_surface_id` and `counted_with_chief` stay separate from the path termination. |
| Return value of `os_optics.local.trace_system_pupil` | For imaging, set both `observation_id="image"` and `expected_surfaces=["L/S1","STOP/stop","L/S2"]` to match your train. Require a counted crossing on the same path and an exact sequence of physical hits preceding that monitor. Each polarization has its own row. The open tail of an escaped ray contributes no finite segment. |
| Native Project with `sequential=...` or `--sequential @launch.json` | Supply a direct train launch, e.g. `{"observation_id":"image","wavelength_nm":550,"origins_mm":[[0,0,-20]],"directions":[[0,0,1]]}`. Optional `optical_axis` and `stop_surface_id` go to the Engine. Probe only `trace.passed` rows. Local hits from `continue_rays` are reconstructed on each face and checked against the clipped trace's image point, directions and, for non-diffractive trains, optical length. A plane intersection alone does not establish active detector acceptance. |
| Native `simulation_result.json` with `crossing_spans={"exit":[-1,2]}` or `--crossing-spans @spans.json` | For each counted `sampled_light` crossing, project along the recorded direction to planes 1 mm behind and 2 mm ahead along the `exit` normal. Establish straight propagation throughout that local interval before using it. Each plane contributes independent segments. No inference across refraction, diffraction or reflection. |

The Engine resolves the observation plane's origin and axes in DESIGN for both `DESIGN` and `DEVICE_LOCAL`
pose declarations. For a counted absorbing crossing, each requested offset divided by `direction_n` must
be nonpositive. With positive `direction_n`, use `[-1,0]` for the incident side. With negative `direction_n`,
use `[0,1]`. A span extending beyond absorption is excluded as `past_absorber`.

## Branches and coverage

The default walks back to the source. At each split, it takes just the prefix through the common surface,
matching sample identity, position and optical length when defined. This handles a beam splitter visited
twice and a grating whose child starts on its parent. `join=False` or `--branch-local` exports only each
branch's recorded part. The Kit compares every available native departure direction with the following point,
including inherited segments. A displacement error above 0.0000001 mm excludes that route as
`direction_mismatch`. This catches a clipped chief replaced by another sample. `directions_checked` counts
the legs checked. With ray data 2.1, a reference-only chief point anywhere on the joined route
excludes the whole path as `nonphysical_chief` if the direction checks pass. Ray data 2.0 lacks these flags.
`terminations=["DETECTED"]` retains rays reaching a detector. A pupil ray removed at an
earlier surface has `termination="STOPPED_AT_SURFACE"` and keeps the chief's outcome in `path_termination`.
`wavelengths_nm` restricts the emitted or probe lines. Repeat `--termination`, `--ray-index` and
`--wavelength-nm` to select several. Use `--expected-surfaces` and `--observation-id` for the Python selections
above. Omit observation IDs from the physical surface list. On ray data the monitor check establishes
geometric crossing only, since the per-sample counted flag is unavailable.

All eligible paths are delivered unless `per_group=N` (`--per-group N`) limits each group of matching source,
wavelength, termination, monitor, surface history and vertex count. Sampling begins nearest the mean in
vertex coordinates, then picks the path farthest from the selected set. This is a geometric sample.
Neither power nor probability follows from these counts.

- `os-mech/polyline-set/1` holds source, frame, units, `path_ids` and matching `paths` with `vertices_mm`.
  `metadata.rays` maps those IDs to the native rows' identities, hits and terminations. The SHA-256 identifiers
  use sorted, compact, ASCII-escaped JSON. The sequential launch and Project are bound separately.
- `metadata.coverage` counts records, eligible, delivered and excluded paths. Multiple branches may share a launch.
  `counted_without_full_train` counts pupil paths counted despite a sequence mismatch. A null check was not made.
  Read `metadata.excluded` for clipped launches, missing crossings, ambiguous joins, samples left out and other reasons.
  Segments of 0.000002 mm or less cannot be probed. The whole affected path is excluded.
- If nothing remains, `OpticalPathError.metadata` retains the evidence. The CLI returns exit 4 and
  `NO_OPTICAL_PATHS` on stderr. Invalid input also exits 4. No fresh file is written.
- Exit 0 means the export completed. Even a clear downstream report covers only these finite segments and this
  pose. Beam envelope, convergence, optical power and manufacturing tolerances need separate checks.
  Retrace after a change to optics or source settings.
