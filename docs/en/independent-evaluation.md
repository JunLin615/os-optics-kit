# Independent evaluation of finished designs

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/independent-evaluation.md)

A study that compares search methods needs one judge that knows nothing about them.
`os_optics_kit.independent_evaluation` takes native Projects under opaque keys and measures each under conditions the
evaluator owns: the profile, the material release, the batch of manufacturing errors and the focus travel. Equal work
is done once. An interrupted run continues where it stopped. The result for one key says what was measured, what
failed and what stayed unknown.

It is an offline tool for the person who runs the comparison, after the search has ended. It does not rank designs and
it returns nothing to a design session. Use [paired tolerance comparison](paired-tolerance.md) to compare two designs
of your own during development.

## Prepare the inputs

One folder per design, named by its key. It holds the native Project and optional notices, and nothing else:

```text
prescriptions/<key>/project.json
prescriptions/<key>/notice-<sha256>
```

Any other file stops the import with `INPUT_NOT_CLEARED`. So does a Project with a word of the study, such as `arm`,
`run`, `team` or `score`, in a field name or in any text. The refusal names the field. All Projects are checked before
a reader sees one and before anything is copied. Keep the table that maps a key to a method, a run or a submission
outside this folder. The evaluator never needs it.

Prepare each Project where it is exported:

```bash
python -m os_optics_kit.independent_evaluation clear project.json --key p01 --out prescriptions
```

`clear` writes neutral descriptions and part, model and state names and drops the search targets. The Engine must read
the copy as the same calculation. Component ids and the attribution of materials stay as they are, so change a name
there yourself if it is refused. The check knows words, not intentions: read the text and the notices before release.

The manifest states what is measured. This [example](../examples/independent-evaluation/manifest.json) is complete:

| Field | Content |
| --- | --- |
| `software` | Engine version and build, Kit version and source digest. `software` below prints yours. A rehearsal may leave them null |
| `producer` | `kind` (`engine` or `synthetic`), `name`, `revision`, `wheel_sha256`. The reader must be the same producer |
| `keys` | `PHYSICAL` when a key is the digest of the design's physical data, else `OPAQUE` |
| `conditions` | By name: `task`, `profile`, `materials`, `batch` (`namespace`, `count`, `table`), `compensation` (`half_stroke_um`, `steps_per_side`), `min_passes` |
| `queue` | Rows of `key` and `condition`. A repeated row is measured once |

Unknown fields are refused. So are fields at any depth, conditions and keys named with a word of the study, such as
`arm`, `run`, `team`, `membership`, `rank` or `score`. In a Project, a field about a seed is refused too, except the
number `seed` that a source, a screen or a rough surface draws its rays from. Names are published as you write them
and the values of a condition are not searched, so choose neutral ones. A batch namespace is `development`,
`validation` or `sealed`. One table cannot serve two namespaces of a task.

## Run

```bash
python -m os_optics_kit.independent_evaluation software
python -m os_optics_kit.independent_evaluation create manifest.json --inputs prescriptions --out evaluation
python -m os_optics_kit.independent_evaluation run evaluation --max-steps 50
python -m os_optics_kit.independent_evaluation run evaluation
python -m os_optics_kit.independent_evaluation status evaluation
python -m os_optics_kit.independent_evaluation export evaluation --out results
python -m os_optics_kit.independent_evaluation compare evaluation LEFT RIGHT
```

`create` checks everything and measures nothing. `run` measures the nominal design first, then each unit of the batch,
and writes one record per step. Give `run` the `--reader` and `--measure` that `create` had. Others are refused with
`READER_MISMATCH`. Exit 2 means that steps are left (or that a comparison is unresolved), 1 that two conditions
differ, 4 that the command was refused.

- **Shared work.** The identity of an evaluation covers the software, the producer, the reader, the whole condition
  except `min_passes`, and the design. Two submissions of one design share it. Another material release, batch or
  focus grid is measured apart, and so is the same lens declared for another wavelength band. Documents with the same
  `evaluation` share one measurement.
- **Same design.** The names of parts, models and states do not matter to the default reader, which compares digests
  of physical data. The name of a glass does: the material release is searched by it. A lens whose glass has another
  name or other data than the release is `UNKNOWN` with `PRESCRIPTION_REFUSED` and never speaks for an equal lens with
  the right one. With a catalog product among the parts, only Projects with the same Engine project hash share, and a renamed
  copy is measured again. `identity.method` says which was used.
- **Restart.** Run the same command again. Finished steps are kept. A step that was cut off is measured again. After
  three cut-off attempts it is recorded as unknown. `--retry-errors` repeats steps that ended in an error, up to the
  same limit. The error stands until a repetition finishes.
- **Materials.** Before it continues a design, `run` has the reader identify it again. A material release that is
  missing or no longer the declared one stops the run, and nothing is recorded.
- **Early end.** A nominal design that fails, or that the reader does not support, ends the evaluation. Its units are
  reported as unknown, never as failed.
- **Several processes** may work on one evaluation folder. Each takes designs no other process holds.
- **Raw evidence** of the reader stays in the evaluation folder, and results cite its digest. `--drop-evidence` keeps
  the digest only. An edited record, changed or missing evidence and a gap in the records are refused. Losing the
  newest records of a design leaves no gap: those steps are measured again and their earlier cost is gone, so keep the
  folder complete.

Except for `software`, the commands refuse to run inside a design or review session or on a folder inside a design
workspace.

### Measure with the installed Engine

The default reader and the Engine function of the [imaging study](imaging-study.md#measure-with-the-installed-engine)
measure real lenses. Install the Engine from a local wheel, set `ENGINE_SHA` to its full Git revision and give both
`create` and `run` the function:

```bash
os-optics-kit study imaging producer --revision "$ENGINE_SHA" --out producer.json
python -m os_optics_kit.independent_evaluation create manifest.json --inputs prescriptions --out evaluation \
  --measure os_optics_kit.study.imaging.acquire:measure
python -m os_optics_kit.independent_evaluation run evaluation --measure os_optics_kit.study.imaging.acquire:measure
```

- `prescriptions` can be a copy of the folder that `os-optics-kit node portfolio export --projects` writes under that
  name. Leave its `ledger.json` and `membership.json` with the analyst. Its keys are `PHYSICAL`.
  Exports of several runs can hold different Projects under one key, for example with another declared band. When you
  merge such exports, give each Project its own `OPAQUE` key.
- `producer` in the manifest is the content of `producer.json`. A request that names another Engine build is not
  measured and ends as `EXECUTION_ERROR`.
- `profile` is a task of the imaging study, complete with `sigma` for a batch. `materials` names a catalog release and
  its digest.
- `batch.table` is what `study imaging batch` writes for that profile. Conditions with another sampling need a table
  for their own profile. Give it the same namespace, name, seed and count, so that the units stay paired.
- `half_stroke_um` may be left out of the profile. If it is there, it must equal the one in `compensation`.

## Read a result

`export` writes `<condition>/<key>.json` ([example](../examples/independent-evaluation/result.json), synthetic) and
`summary.json`. A document names its own key, digests, values and reason codes. It holds no path, no text of the
Project, no message of the reader and no other key.

| Status of a reading | Possible outcome |
| --- | --- |
| `MEASURED` | `PASS`, `FAIL`, or `UNKNOWN` when another requirement stays open |
| `PHYSICAL_VETO` | `FAIL`: the design cannot exist or work, for example two bodies overlap |
| `UNSUPPORTED`, `UNKNOWN`, `EXECUTION_ERROR` | `UNKNOWN` only |

A profile without any limit on a position gives `MEASURED` with the outcome `UNKNOWN` and the reason
`NO_LIMIT_DECLARED`. The values, the best MTF and its position are reported, but the optimum is not called settled. Only a
physical veto can still fail a design or a unit, and a declared target can still be missed.

`numerical` says how far a reading can be trusted. A focus position counts as `measured` when its pupil grids agree,
or when the profile has one grid only. Then `converged` is null. A position whose grids disagree counts as
`unknown`, and one that was never tried as `unreached`.

`target` is the stricter requirement on the nominal design. The track length is a property of the prescription, so
one above `target_max_ttl_mm` of the profile is a `FAIL` even when the image could not be measured. The reading
itself then stays `UNSUPPORTED` or `UNKNOWN`. Missing diffraction alone never fails a target. The default reader
takes the track length from the imaging study. A condition without a material release does not use that study, and the
length stays unknown.

A unit passes or fails only under its own draw (`sample`) and its own perturbed assembly (`assembly`). A veto without
them, or with those of another unit, is recorded as an execution error and stays unknown.

`robust.counts` always adds up: passed, failed and unknown make the planned number of units. `pass_bounds` is the
smallest and largest yield the unknown units allow. With `min_passes` at 52 of 128, 52 passes with one unknown are a
`PASS`, 51 with one unknown are `UNKNOWN`, and 51 with none are a `FAIL`. `joint` joins the nominal target and the
yield of this one design. A design with the image quality and another with the yield never add up to a delivery.

For every unit, `original` is the sensor position as built and `compensated` is the best position within the travel,
with its shift, the worst field and direction, and whether the shift lies at the limit. A position is identified by its
step on the travel. A reader may return the shift with a rounding residual far below one step: the exact length of the
step is kept, and a residual at zero still means the original position. `coverage` counts the sensor positions that
were planned, reached and measured.

`cost` includes repeated attempts. `cpu_us` and `wall_us` cover the work on a design from step to step, with its
checks and files. `reader_cpu_us` and `reader_wall_us` are the part spent in the reader. CPU time is that of the
evaluating process and its ended child processes. `bytes_written` counts every record and evidence file as written.
The time of writing a design's last record in a run, and the queue file and copied Projects, are not included.
`import` is the first identification of the Project. A step that died with its process has no reading of its time,
so `complete` is false. A shared evaluation shows its full cost in every document and counts once in `summary.json`.

## Check the sampling

`compare` pairs two conditions of the same designs unit by unit. They must differ in their sampling only. The error
table may name another profile digest, but its draws must be the same.

| What differs | What must agree by default |
| --- | --- |
| `steps_per_side` | No changed decision, no unit with a usable position on one side only, and 95% of the best MTF values within 0.005 |
| `field_radii`, `azimuths_deg` | At every common sensor position of every unit: common directions and the worst values over the field, within 0.005 in MTF and 0.01 in relative illumination |
| `pupil_samples` | The same limits in every direction, at two really different densities |

In all cases the nominal designs must agree in their decisions, in MTF and in relative illumination. Where neither
side has a usable position, both must fail for the same reasons at every position they share. For field and pupil
checks no reading may exceed a limit, and no requirement may change its answer at a common position. That includes MTF:
0.200 against 0.199 is within the tolerance, but with a limit of 0.2 the two differ, even if the unit passes elsewhere.
Two field samplings need directions in common. The report gives the largest difference in distortion and how often
the worst field moved. When several samplings differ at once, all their rules apply except the 95% allowance.

An unknown or missing value, or a profile without limits, leaves the comparison `UNRESOLVED`, unless the readings at
hand already rule out agreement. So does any other difference between the conditions, which `not_comparable` names.
Designs queued under one of the two conditions only are counted as `unpaired` and are not judged. `--policy` takes a
JSON file with other limits.

## Readers

A reader measures. It has `producer`, `configuration`, `identify(project, condition)`, `nominal(project, condition)`
and `unit(project, condition, index)`. A reading holds the value in every direction at every position in `grid`, or
null. Field and pupil checks need it. It stays in the evaluation folder. Every reading is checked before it is
written: a pass without an MTF or without its position, a failure without evidence or with an undecided position, a
measured position without converged grids, or a focus position the condition does not allow is recorded as an
execution error. So is a decision or a settled optimum that contradicts the grid or, without a grid, the original
position. A physical veto without a grid means that every position fails for the stated reasons. If the reasons depend
on the position, give the grid. Projects for which `identify` returns the same `prescription` share a measurement, so
it must differ wherever a reading could.

The default reader uses the installed Engine and Kit. It loads each Project with the Engine and reports invalid optical
bodies as a physical veto. Polychromatic diffraction on one common sensor needs the Kit's common-plane imaging study
(`os_optics_kit.study.imaging`), a material release in the condition, and a measurement function, given as
`--measure MODULE:NAME`. `os_optics_kit.study.imaging.acquire:measure` asks the installed Engine. Without a release, a
valid design is `UNSUPPORTED` with `DIFFRACTION_UNAVAILABLE`. Without the function the reason is `MEASUREMENT_UNAVAILABLE`.
The [MTF of a run](mtf.md) normalizes each wavelength separately. It hides lateral colour, so it is not used instead.

Supply your own reader with `--reader MODULE:NAME`, a function called with the manifest's `producer`. The evaluation
records the name, the source file digest and the settings of the reader and of the measurement function. The function
must be defined at module level. An object states every setting that can change a reading as JSON in its attribute
`configuration`, or `{}` when it has none. Leave out counters and caches. A run with other settings is refused.
Imported modules are not followed and the `producer` is what the evaluator declares, so state
the version of a larger adapter there. For a rehearsal of the whole procedure with real Projects and invented
readings, run:

```bash
python docs/examples/independent-evaluation/rehearsal.py --out run-rehearsal --task wide
```

Every result it exports has `"synthetic": true`. It measures no lens.

## Use it from Python

```python
from os_optics_kit import independent_evaluation as ie
from os_optics_kit.independent_evaluation.kit_reader import KitReader


def evaluate(manifest, inputs, folder, measure=None):
    reader = KitReader(manifest["producer"], measure=measure)
    ie.create(manifest, inputs, folder, reader)
    ie.run(folder, reader)
    return [ie.result(folder, row["key"], row["condition"]) for row in manifest["queue"]]
```
