# Check paired assemblies on one detector plane

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/imaging-study.md)

`study imaging` adds opt-in, file-based stages to [studies](studies.md). Kit preserves the native
Project, generates paired assemblies, checks Engine receipts and applies caller-supplied limits.
Engine owns the rays, diffraction, transmission and projected pupil. A quick read, a spot radius and
an older MTF normalized by each line's own DC cannot establish common-plane acceptance.

## Run a small consumer example

Use a source checkout with the public catalog snapshot `2026-10-28.1` installed. Use a fresh output
directory. The original [sequential probe](../farema/optics/probe.seq) and its
[Zemax text counterpart](../farema/optics/probe.zmx) encode the same stack in cm and mm respectively.
The [native copy](../farema/optics/probe.json) embeds material data from that snapshot.
The imported prescription has an independent stop and a cemented doublet followed by a singlet.
The fixed detector is at Z = 26.5 mm. The track from the first refracting vertex is 25.5 mm and
the axial rear gap is 18 mm. A valid import alone makes no performance claim.

```sh
os-optics-kit study imaging import docs/farema/optics/probe.seq \
  --profiles docs/farema/optics-v0.3.json --task wide-angle --catalog-version 2026-10-28.1 \
  --out run-optical/design.json
os-optics-kit study imaging batch run-optical/design.json --namespace development \
  --name example --seed 7 --out run-optical/table.json
os-optics-kit study imaging assemble run-optical/design.json --batch run-optical/table.json \
  --unit 0 --out run-optical/unit.json
```

Generate **synthetic** receipts for three positions at two sampling levels. The fixture checks
arithmetic and orchestration only. It does not predict the performance of the probe.

```python
from pathlib import Path
from os_optics_kit import workflow_common as wc
from os_optics_kit.study.imaging.focus import offsets
from os_optics_kit.study.imaging.measurement import request
from scripts.common_plane_fixture import SYNTHETIC, measured

out = Path("run-optical")
unit = wc.read_json(out / "unit.json")
wc.write_json(out / "producer.json", SYNTHETIC)
for shift in offsets(unit["profile"]["half_stroke_um"], 1):
    for density in (129, 257):
        sample = request(unit, shift, density, SYNTHETIC)
        reading = measured(sample)
        wc.write_json(out / "receipts" / (sample["request_hash"] + ".json"), reading)
        if shift == 0 and density == 129:
            wc.write_json(out / "example.json", reading)
```

```sh
os-optics-kit study imaging request run-optical/unit.json --samples 129 \
  --producer run-optical/producer.json --out run-optical/request.json
os-optics-kit study imaging consume run-optical/request.json run-optical/example.json \
  --out run-optical/check.json
os-optics-kit study imaging focus run-optical/unit.json --n 1 --producer run-optical/producer.json \
  --receipts run-optical/receipts --out run-optical/focus.json || test "$?" -eq 2
```

The minimum in `check.json` is 1/3. Expect exit 2 and `UNKNOWN` in `focus.json`. All three positions
converge at 257, but the [provisional profiles](../farema/optics-v0.3.json) leave relative EFL
tolerance, minimum illumination and maximum distortion unset. Supply approved values in a new
profile revision before deciding those gates. The error scales and [consumer readings](../farema/optics/j1-v1.json)
are synthetic. The three envelopes, tolerance table, assembly counts, half-stroke, pass threshold
and grid policy are data. No study has been certified.

## Inputs and pairing

- Select `wide-angle`, `fast-compact` or `compact-telephoto` from the supplied file, or provide another
  versioned profile. `task_profile` merges common fields and per-task overrides. A task-specific
  table replaces that whole common table. Use `import_prescription` on a file or `prepare` on a
  native Project. Import checks the pinned materials against the exact catalog including dispersion,
  band and bulk loss. Reimport after any edits. A catalog change changes the measurement identity.
  Match the declared `temperature_c` to the task. A self-contained anonymous Project keeps the
  portfolio `key` through qualification. Verify it
  against the exported directory name. A comparison requires the same catalog on every draw.
- The adapter uses an infinity object, air at 20 °C, a flat +Z detector, one physical stop and
  separate round optical bodies, with one model per cemented group. Supported surfaces are planes,
  spheres, conics and even aspheres through A16. Split groups at air gaps. Use one configuration.
  The nominal detector stays fixed. Component-relative sensors and angular acceptance below 90°
  are unsupported. On finite sensors, each measured chief must land in the active area, including
  any offset and excluding a central obstruction. Manufacture starts from a centered stack. Engine checks
  solid validity and overlap. Kit uses its continuous section bounds for glass, air and rear
  clearances. A loose lower bound alone cannot prove a violation. Unresolved contact remains unknown.
- `assemblies.batch` creates an addressable table. The supplied profile uses 32 development and 128
  validation units. Search requires an explicit `--count`. Each scalar is an independent standard
  normal conditioned on ±3 input standard deviations. Its address includes task, namespace, batch
  name, seed, zero-based unit, error type, object-side group ordinal, within-group member and axis.
  Use `--ordinals` with a JSON map from instance ID to increasing positive slot number to leave holes
  for missing groups. Use the same map for nominal and every manufactured copy.
- `assemble` without a table or unit yields the nominal assembly. Curved radii get signed fractional
  errors. A cemented interface moves once. Glass thicknesses and air spaces propagate downstream.
  Each group moves in X and Y and tilts about the first vertex, first about design X then Y, in
  radians. Absolute sensor Z has its own draw. Derive the final gap from that sensor.
- Keep evaluation in a separate evaluator workspace. `commit-sealed` takes the design, `--name` and
  repeated `--exclude-seed` values for previous batches. Archive the digest independently. Give
  `assemble` the private `--commitment`, archived `--digest` and unit. Keep the seed, assemblies,
  observations and judgments out of search. The one-shot commitment checks integrity. Isolation
  and timing of disclosure belong to the host. Kit denies creation and opening of sealed batches
  to host-bound portfolio sessions. Sealed tables cannot tune a grid.

## Exchange one position

`measurement.request` accepts an assembly, displacement in mm, pupil density and
`producer(kind, name, revision, wheel_sha256=...)`. Use `engine` with an exact source revision and
wheel SHA-256, or `synthetic` for an identified fixture. The [study request](evaluation-adapter.md)
contains the shifted Project, hashed `labels.imaging` specification and `labels.focus_lock`.
The hash covers the profile, catalog, assembly, actuator, producer and requested fields.
An evaluator returns JSON under `<request_hash>.json`. `measurement.consume` checks a single level.
Check `producer.kind` in the command output before interpreting a pass. A synthetic result only
describes the supplied fixture.
`measurement.evaluate` calls a supplied reader at successive levels. The serialized receipt carries
`api`, `model`, `producer`, `units`, `request_hash`, `status`, `pupil_samples` and `seconds`.

| Required evidence for `MEASURED` | Convention |
| --- | --- |
| `sensor`, `chief_nm`, `f_eff_mm`, `f_number` | Preserve the physical origin, image sign and basis vectors. Report measured effective focal length separately from the prescribed `f0_mm`. |
| Ordered `fields` | Angle `atan(r h / f0)` in radians, azimuth in degrees, incident direction in design coordinates. Count the axis once. The profiles have 33 directions at every full level. |
| `chief_uv_mm`, `point_xyz_mm`, `basis_uv`, `direction` | The image point is the detector origin plus u and v times the chief coordinates. On axis use x/y. Off axis use radial and perpendicular in that order. |
| `lines`, `mtf` | Per wavelength in vacuum nm, supply transmitted `dc` per incident power, `projected_sr`, two unit-DC complex `otf` pairs and the same `origin_uv_mm`. Preserve phase and lateral color. No pixel response. Frequency is cycles/mm. |
| `relative_illumination`, `distortion`, `lost_rays` | Identify clipped or lost rays. Sum incident-weighted projected irradiances first and divide by the same assembly's axial value. At the chief wavelength subtract the on-axis point and the signed ideal vector, then divide the error norm by `f_eff tan(theta)`. The axis convention is zero distortion. |

Kit checks the reported magnitude against `abs(sum(w D H) / sum(w D))` on each axis. For
`w=(.25,.5,.25)`, `D=(1,.5,1)` and `H=(.6,-.2,.6)` expect 1/3. Equal DCs give .2.
A dark line can have null transfer. Zero total flux has no normalized measurement.
For a passive system in air, `dc` is between 0 and 1 and `projected_sr` between 0 and π sr.

Keep `UNSUPPORTED`, `UNKNOWN` and `EXECUTION_ERROR` separate and include a reason.
`OBSTRUCTED` needs an independent physical veto with surface, field and evidence.
A missing receipt is an input error. An explicit unknown is evidence. The full comparison tries
129, 257 and, when needed, 513 samples. Every adjacent MTF change must be at most .005 and every
relative illumination change at most .01, without a gate crossing. An unresolved last pair gives
unknown. A quick request with `--quick 0 .5 .8 1` takes only the first density and cannot qualify.

## Focus, collect and compare

1. Run `focus` on the nominal assembly with no `--n`. For every unit, use `--n N` and provide
   receipts for `j a / n`, including zero, with `j` from `−n` to `n`. Convert the half-stroke
   `a` from µm to mm once. Positive moves lengthen the track. Recheck geometry and all gates
   at each move. Every field, color and direction shares one plane.
2. Inspect `uncompensated`, `selected`, `outcome`, `optimum`, `best_mtf_bounds` and `positions`.
   Among positions meeting the other base gates, maximize the minimum MTF. Break ties by the
   smaller absolute shift then the smaller signed shift. One proved passing command suffices for
   a pass even when the optimum is unresolved. An independent mechanical veto can avoid a trace.
   TTL and rear exclusion counts use one denominator of positions with both axial lengths known,
   including optical exits. Strict violations count independently and can coincide. Equality passes.
   Coverage and missing counts accompany the fractions and have no effect on yield.
3. Use `collect DESIGN NOMINAL UNIT... --out DIR/lens.json` once per lens. It regenerates draws,
   requests and gates from raw receipts one unit at a time. Keep the raw files. The compact table
   preserves their position digests. `qualify DESIGN DIR/lens.json` checks one nominal design and
   one complete validation or sealed batch. The pass-count interval is [passes, passes + unknowns].
   With a threshold of 52, counts 52, 51 and 51 with one unknown give pass, fail and unknown.
4. Put the three development tables in one directory at `n=64`. `compare DESIGN DEV_DIR` takes
   its task from DESIGN and compares nested `n=4,8,16,32` against 64 on identical units.
   Per design allow at most one pass disagreement and require at least 95% of comparable best
   MTFs within .005. Inspect the reasons for infeasible pairs. `VALIDATE` requests the smallest
   qualifying grid. Append `--validation DIR` for each fresh 128-unit batch measured at twice
   the requested n. Qualification and joint delivery must stay unchanged. Escalation needs
   a fresh name and seed. `REVIEW` means unresolved evidence or no qualifying grid.
   `COMPARED` describes only the supplied evidence, including its producer.

All commands require a new `--out` file. Exit 0 denotes a completed operation or a pass, 1 a
confirmed failure, 2 an unknown or incomplete decision, 3 an unsupported model and 4 an error.
A completed import or a single measured level makes no acceptance decision. See the
[bounded exchange](../../scripts/imaging_probe.py), [timing driver](../../scripts/imaging_benchmark.py)
and [delivery guide](delivery.md) for the producer, resource and independent evaluation boundaries.

## Send a native probe to an independent producer

Use a source checkout and an environment with Engine installed from a local development wheel.
Set `ENGINE_SHA` to the full Git revision used to build that wheel. The scripts compare the installed
Engine bytes to the wheel and record its SHA-256. Use the extended public catalog `2026-12-03.1`
for this probe's material loss data. Run from the Kit root.

```sh
python -B scripts/imaging_probe.py --engine-revision "$ENGINE_SHA" --catalog-version 2026-12-03.1 \
  --out run-exchange --requests-only
python -B scripts/imaging_benchmark.py --engine-revision "$ENGINE_SHA" --catalog-version 2026-12-03.1 \
  --task fast-compact --phase search --steps 4 --out run-timing --smoke
```

The [exchange input](../farema/optics/j1-v1.json) specifies a non-study lens at 50 cycles/mm. The
original perturbed stack and its 90° rotation use the same draw. The short lens clips the wide-angle
task's edge, so this probe uses its own focal scale of 22.274863314354427 mm and 2 mm semi-height.
`requests/` contains the six native requests for the two poses and three densities. The separate
`obstruction/request.json` moves the stop by 4 mm in X.

For a producer comparison, repeat the first command with a new output directory and replace
`--requests-only` with `--receipts DIR`. Supply the following files under DIR.

- For each pose, `<request_hash>.json` at the densities needed to converge. Matched fields in
  co-rotating sensor coordinates must agree within 1e−8 mm at the chief ray and the profile tolerances
  for MTF and illumination. Compare effective focal lengths to 1e−8 mm, F-numbers to 1e−8 and
  fractional distortions to 1e−7. No optical gate may flip. Opposite fields must differ above the
  fixture's roundoff floor. Inspect the differences against the sampling errors.
- `spectral.json` with `input` equal to `spectral-input.json`, `unequal_mtf` = 1/3 and `equal_mtf` = .2
  to 1e−12. Put a forced unresolved run of the original requests in `unresolved/`. The final
  257–513 comparison must show the violation. Include `obstruction/request.json` and its matching
  `obstruction/receipt.json` with an independent veto. A different request or build is rejected.

Omit both options to run bounded native diagnostics and a separate synthetic rehearsal. This mode
returns 3 with the unsupported common-plane result. Inspect `report.json`, `radiometry.json` and the
two legacy MTF analyses. Traced beam clipping can coexist with unknown power outside the samples.
It cannot by itself establish the independent veto.

The [timing input](../farema/optics/benchmark-v0.3.json) scales an original probe to each mechanical
envelope. These lenses do not establish feasibility. `--smoke` runs a warm-up and three short cycles,
each reading four saved cases including one overlap, two quick candidates per sequence, two nominal
designs and one paired unit per design. Without a producer only geometry and first-order diagnostics
are timed. Check `optical_evidence`, actual calls and position coverage in `timing.json`.
In Python, add a positive `n` and a versioned `producer` to the plan from `manifest` before calling
`replay_cycles`. Return the raw levels from `consume` for a quick read and `evaluate` for each full
position. Paired designs share sample IDs. Each measurement request must be distinct within a
cycle. Only complete Engine coverage can report `MEASURED`. Synthetic or shortened runs with
measurements report `PARTIAL`.
Use `--manifest-only` without `--smoke` to inspect the planned search, validation or additional
refinement inputs without measuring them. For authorized timings, `--evaluator module:function`
takes one request and returns one receipt in process. Keep validation at the chosen grid separate
from the new positions at twice that resolution. The driver reports local CPU and elapsed maxima,
process peak memory, I/O when available and bytes of saved action records. It cannot meter children
or establish deployment capacity.
