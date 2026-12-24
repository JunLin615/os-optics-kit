# Check paired assemblies on one detector plane

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/imaging-study.md)

`study imaging` adds opt-in, file-based stages to [studies](studies.md). Kit preserves the native
Project, generates paired assemblies, checks Engine receipts and applies caller-supplied limits.
Engine owns the rays, diffraction, transmission and projected pupil. A quick read, a spot radius and
an older MTF normalized by each line's own DC cannot establish common-plane acceptance.

## Use one operation on its own

Each operation needs only its own settings. A single measurement needs this profile, saved as `run-bench/bench.json`. It
has no batch, grid, pass count or limit. Its 128 pupil samples are measured as given. Glass loss is left out,
because the example Project has no transmittance data.

```json
{"schema": "os-optics-kit.imaging-task.v1", "task": "bench", "wavelengths_nm": [486.13, 587.56, 656.27],
 "incident_weights": [0.25, 0.5, 0.25], "chief_nm": 587.56, "field_radii": [0, 1], "azimuths_deg": [0, 90],
 "image_sign": 1, "pupil_samples": [128], "f0_mm": 22.27, "height_mm": 2, "frequency_cyc_per_mm": 50,
 "losses": {"interfaces": true, "bulk": false}}
```

```sh
os-optics-kit study imaging import docs/farema/optics/probe.json --profiles run-bench/bench.json \
  --out run-bench/design.json
os-optics-kit study imaging assemble run-bench/design.json --out run-bench/lens.json
os-optics-kit study imaging request run-bench/lens.json --samples 128 --producer run-bench/producer.json \
  --out run-bench/request.json
os-optics-kit study imaging evaluate run-bench/lens.json --producer run-bench/producer.json \
  --receipts run-bench/receipts --out run-bench/reading.json
os-optics-kit study imaging focus run-bench/lens.json --shifts-mm -0.08 0.011 0.05 \
  --producer run-bench/producer.json --receipts run-bench/receipts --out run-bench/focus.json
os-optics-kit study imaging agreement run-bench/reading.json run-bench/denser.json --mtf-tolerance 0.005 \
  --illumination-tolerance 0.01 --out run-bench/agreement.json
```

`run-bench/producer.json` names the producer, and `run-bench/receipts` holds one receipt per request hash
([Exchange one position](#exchange-one-position)). An Engine with sensor imaging can fill it
([Measure with the installed Engine](#measure-with-the-installed-engine)). Pass `--samples 64 128` (with both
convergence tolerances in the profile) or `--settings FILE` to `evaluate` or `focus` to sample the same lens another
way. The profile's `sampling_qualification` does not carry over to other settings. `denser.json` is such a second reading.

Add a group to the profile only for the operation that uses it.

| Add | To |
| --- | --- |
| Any of `base_min_mtf`, `min_illumination`, `max_distortion`, `f_number`, `efl_relative_tolerance`, `base_max_ttl_mm`, `min_rear_mm`, `min_glass_mm`, `min_air_mm` | decide that limit. An absent limit gives no gate and is listed in `limits_not_declared`. With none, the outcome is `NOT_ASSESSED`. `null` keeps an illumination, distortion or focal length decision open. `min_glass_mm` can be `{"default": 0.35, "MATERIAL": 0.2}`. It is a manufacturing limit and decides on the nominal lens. A manufactured unit keeps the reading, and its solids and air gaps are still checked. Alone it judges no unit: units are then `NOT_ASSESSED` and have no pass count. |
| `target_min_mtf`, `target_max_ttl_mm` | set a stricter goal for the nominal lens in `qualify`. They never decide a position. Each level reports `target_mtf` beside its outcome. |
| Two or more `pupil_samples` with `mtf_tolerance` and `illumination_tolerance` | compare densities. `refinement` is `adaptive` (stop at the first agreeing pair) or `all` (measure every density and decide on the last pair). |
| `sigma` | make manufactured assemblies. Give radius as `radius_fraction` or `radius_mm` and thickness as `thickness_fraction` or `thickness_mm`, in any mix. Leave out an error that does not apply. `truncate_sigma` (3 when absent) sets where the normal draws end. |
| `stop_position`: `independent` or `proportional` | give the stop its own air error on each side, or keep its fraction of the air gap. A coplanar stop follows its vertex. |
| `first_order`: `as_built` or `centered` | take focal length and F-number from the assembly, or from the same axial stack without decenters and tilts. Distortion uses the same focal length. |
| `losses`: `{"interfaces": false, "bulk": false}` | leave out surface or glass losses. Clipping always counts. |
| `materials`, `temperature_c`, `--catalog-version` | restrict the glasses, check the temperature, or compare glass data with a catalog release. A sequential file always needs the release. |
| `half_stroke_um` | limit the sensor travel and allow `--n`. `--shifts-mm` takes any distinct signed moves, with or without zero. |
| `samples`, `min_passes`, `grid` | run a study: batch sizes, a pass count and nested focus grids. |

One density gives the status `MEASURED` and `convergence: NOT_CHECKED`. Its limits are decided at that density. If
earlier evidence qualified the setting, name it in `sampling_qualification` as
`{"basis": "...", "evidence_sha256": "..."}`. Kit repeats that record and does not check it. Convergence stays
`NOT_CHECKED`. Only an agreeing pair of densities gives `CONVERGED`. A reading the producer could not resolve stays
`UNKNOWN`, and a proven obstruction or invalid solid still fails.

`agreement` compares two positions or two focus results of one lens and draw. Common fields are compared one by one.
Different field sets are compared by their worst MTF, illumination and distortion. Focus results can use any two sets of
moves. It reports the differences, exceeded tolerances and changed decisions, and `UNKNOWN` without common evidence.

Two example files show complete studies. [v0.4](../farema/optics-v0.4.json) has 17 fields, one fixed density of 64 and
nine focus positions, with calibration pending. [v0.3](../farema/optics-v0.3.json) has 33 fields and refines up to 513
samples. They are data for one client. Neither limits the number of elements or aspheres, the outer diameter or the kind
of glass, so a client with such rules checks them on its own. The rest of this page follows v0.3.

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
  A nominal lens qualifies only at its own detector plane. Component-relative sensors and angular acceptance below 90°
  are unsupported. On finite sensors, each measured chief must land in the active area, including
  any offset and excluding a central obstruction. Manufacture starts from a centered stack. Engine checks
  solid validity and overlap. Kit uses its continuous section bounds for glass, air and rear
  clearances. A loose lower bound alone cannot prove a violation.
  A curved wall exactly at its limit can stay unknown, so leave a small margin. Unresolved contact remains unknown.
- `assemblies.batch` creates an addressable table. The supplied profile uses 32 development and 128
  validation units. Search requires an explicit `--count`. Each scalar is an independent standard
  normal conditioned on ±3 input standard deviations. Its address includes task, namespace, batch
  name, seed, zero-based unit, error type, object-side group ordinal, within-group member and axis.
  Use `--ordinals` with a JSON map from instance ID to increasing positive slot number to leave holes
  for missing groups. Use the same map for nominal and every manufactured copy.
- `assemble` without a table or unit yields the nominal assembly. A positive radius error lengthens a radius of
  either sign. A fraction and an absolute error share their standard draw. A cemented interface moves once. Glass thicknesses and air spaces propagate downstream.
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
| `lines`, `mtf` | Per wavelength in vacuum nm, supply transmitted `dc` per incident power, `projected_sr`, two unit-DC complex `otf` pairs and the same `origin_uv_mm`. With an optional `incident_area_mm2` on the receipt, each line also gives `transmitted_mm2`, and `dc` must be their ratio. Preserve phase and lateral color. No pixel response. Frequency is cycles/mm. |
| `relative_illumination`, `distortion`, `lost_rays` | Identify clipped or lost rays. Sum incident-weighted projected irradiances first and divide by the same assembly's axial value. At the chief wavelength subtract the on-axis point and the signed ideal vector, then divide the error norm by `f_eff tan(theta)`. The axis convention is zero distortion. |

Kit checks the reported magnitude against `abs(sum(w D H) / sum(w D))` on each axis. For
`w=(.25,.5,.25)`, `D=(1,.5,1)` and `H=(.6,-.2,.6)` expect 1/3. Equal DCs give .2.
A dark line can have null transfer. A wavelength of incident weight 0 can be left out of `lines`, as the installed Engine
does not measure it. Zero total flux has no normalized measurement.
At frequencies near zero the sum over pupil samples can give a color a modulus slightly above 1. Up to 1.0001 is accepted,
and `mtf` is then 1.
For a passive system in air, `dc` is between 0 and 1 and `projected_sr` between 0 and π sr.

Keep `UNSUPPORTED`, `UNKNOWN` and `EXECUTION_ERROR` separate and include a reason.
`OBSTRUCTED` needs an independent physical veto with surface, field and evidence.
A missing receipt is an input error. An explicit unknown is evidence. The full comparison tries
129, 257 and, when needed, 513 samples. Every adjacent MTF change must be at most .005 and every
relative illumination change at most .01, without a gate crossing. An unresolved last pair gives
unknown. A quick request with `--quick 0 .5 .8 1` reads those field radii at any one density and cannot qualify.

## Measure with the installed Engine

```sh
os-optics-kit study imaging producer --revision "$ENGINE_SHA" --out run-bench/producer.json
os-optics-kit study imaging measure run-bench/request.json --out run-bench/receipt.json
os-optics-kit study imaging evaluate run-bench/lens.json --producer run-bench/producer.json \
  --receipts run-bench/receipts --measure --out run-bench/reading.json
```

`producer` identifies the installed Engine: its build, the Git revision you state and the SHA-256 of its wheel. It compares
every installed file with the wheel. Add `--wheel FILE` when the Engine was not installed from a local wheel. `measure`
answers one request. `--measure` on `evaluate` or `focus` measures only the receipts that are missing and keeps
the others, so an interrupted search continues. In Python use `acquire.installed_producer` and `acquire.measure`.

`focus` asks the Engine for all missing positions of one density together, up to 8 in one request, so the lens is not
traced again for each. On the public probe this took about 30% less time for three positions and 25 to 40% less for eight. Every
position still gets its own receipt under its own request hash, with an equal share of the time in `seconds`. Its values
agree to about 1e−10 with a measurement of that position alone. In Python pass `acquire.measure_positions` and
`together=True` to `focus`.

Kit sends one density per request without a convergence tolerance and compares densities itself. The Engine traces the rays,
the pupils and the glass and surface losses. Kit renames its results, checks frames, fields, wavelengths and losses, and
recomputes the polychromatic MTF from the reported colors. A dark color, an opaque field and an unresolved ray stay
different answers. With `first_order: centered` a second request reads the focal length and F-number of the centered stack.

The measurement covers refractive lenses with plane, spherical, conic or even aspheric faces and a physical stop, tilts and
decenters included ([Engine sensor imaging](https://github.com/JunLin615/os-optics/blob/main/docs/engine/SENSOR_IMAGING.md)). Anything else, or an
Engine without that report, gives `UNSUPPORTED`. Glass loss needs transmittance data in the Project's catalog. Without
it the status is `UNSUPPORTED` and the outcome `UNKNOWN`, unless the profile sets `bulk` to `false`. Time grows with the square of the density: a
33-field lens takes about half a minute at 129 samples and several minutes at 513.

A stop on a lens surface is the one named in the Project's `system_aperture.stop_surface_id`. Set `image_sign` to -1 for a
relay lens whose image has the same orientation as the scene. The receipt then states the size of the focal length. A lens that forms the
other orientation gives `UNSUPPORTED`, and so does such a relay with `first_order: centered`. When another edge limits
the axial beam before the stop does, there is no F-number. The reading stays usable if the profile sets no `f_number` limit.

## Focus, collect and compare

1. Run `focus` on the nominal assembly with no moves for its own plane. For every unit, use `--n N` and provide
   receipts for `j a / n`, including zero, with `j` from `−n` to `n`, or `--shifts-mm` with your own moves. Convert the half-stroke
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
   one complete batch. Use draws that no design choice used for a yield claim. The pass-count interval is [passes, passes + unknowns].
   With a threshold of 52, counts 52, 51 and 51 with one unknown give pass, fail and unknown.
4. Put the three development tables in one directory at `n=64`. `compare DESIGN DEV_DIR` takes
   its task from DESIGN and compares nested `n=4,8,16,32` against 64 on identical units. It counts passes, so
   it needs a position limit. Without one, use `agreement` on two focus results.
   Per design allow at most one pass disagreement and require at least 95% of comparable best
   MTFs within .005. Inspect the reasons for infeasible pairs. `VALIDATE` requests the smallest
   qualifying grid. Append `--validation DIR` for each fresh 128-unit batch measured at twice
   the requested n, or on the next grid of the list. Each grid must be a multiple of the one before
   it because one fine reading supplies the coarser grids. Qualification and joint delivery must stay unchanged. Escalation needs
   a fresh name and seed. `REVIEW` means unresolved evidence or no qualifying grid.
   `COMPARED` describes only the supplied evidence, including its producer.

All commands require a new `--out` file. Exit 0 denotes a completed operation or a pass, 1 a
confirmed failure, 2 an unknown or incomplete decision, 3 an unsupported model and 4 an error.
A completed import or a consumed receipt makes no acceptance decision. See the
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
`requests/` contains nine native requests: three densities each for the two poses and for `unresolved.json`, the same
stack with tolerances of 1e−12 that no density here can meet. The separate
`obstruction/request.json` moves the stop by 4 mm in X.

For a producer comparison, repeat the first command with a new output directory and replace
`--requests-only` with `--receipts DIR`. Supply the following files under DIR.

- For each pose, `<request_hash>.json` at the densities needed to converge. Matched fields in
  co-rotating sensor coordinates must agree within 1e−8 mm at the chief ray and the profile tolerances
  for MTF and illumination. Compare effective focal lengths to 1e−8 mm, F-numbers to 1e−8 and
  fractional distortions to 1e−7. No optical gate may flip. Opposite fields must differ above the
  fixture's roundoff floor. Inspect the differences against the sampling errors.
- `spectral.json` with `input` equal to `spectral-input.json`, `unequal_mtf` = 1/3 and `equal_mtf` = .2
  to 1e−12. Put the receipts for the `unresolved.json` requests in `unresolved/`. The final
  257–513 comparison must show the violation. Include `obstruction/request.json` and its matching
  `obstruction/receipt.json` with an independent veto. A different request or build is rejected.

Omit both options to measure these cases with the installed Engine, on `--jobs N` processes, and check them in the same
way. `report.json` then has `status: COMPARED`. This takes about 20 minutes of CPU time.

`--legacy` runs bounded native diagnostics and a separate synthetic rehearsal instead. They decide no gate. An Engine
without sensor imaging runs them too and returns 3. Inspect `report.json`, `radiometry.json` and the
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
