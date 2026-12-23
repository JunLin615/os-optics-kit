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

Any other file stops the import with `INPUT_NOT_CLEARED`. Keep the table that maps a key to a method, a run or a
submission outside this folder. The evaluator never needs it. Copy the folder out of the design workspace first.

The manifest states what is measured. This [example](../examples/independent-evaluation/manifest.json) is complete:

| Field | Content |
| --- | --- |
| `software` | Engine version and build, Kit version and source digest. `software` below prints yours. A rehearsal may leave them null |
| `producer` | `kind` (`engine` or `synthetic`), `name`, `revision`, `wheel_sha256`. The reader must be the same producer |
| `keys` | `PHYSICAL` when a key is the digest of the design's physical data, else `OPAQUE` |
| `conditions` | By name: `task`, `profile`, `materials`, `batch` (`namespace`, `count`, `table`), `compensation` (`half_stroke_um`, `steps_per_side`), `min_passes` |
| `queue` | Rows of `key` and `condition`. A repeated row is measured once |

Unknown fields are refused. So are fields at any depth, conditions and keys named with a word of the study, such as
`arm`, `run`, `team`, `membership`, `rank` or `score`. Names are published as you write them and values are not
searched, so choose neutral ones. A batch namespace is `development`, `validation` or `sealed`. One table cannot serve
two namespaces of a task.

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
- **Same design.** Names inside a Project do not matter when the Kit has a digest of physical data
  (`os_optics_kit.delivery`). Without one, only Projects with the same Engine project hash share, and a renamed copy
  is measured again. `identity.method` says which was used.
- **Restart.** Run the same command again. Finished steps are kept. A step that was cut off is measured again. After
  three cut-off attempts it is recorded as unknown. `--retry-errors` repeats steps that ended in an error, up to the
  same limit. The error stands until a repetition finishes.
- **Early end.** A nominal design that fails, or that the reader does not support, ends the evaluation. Its units are
  reported as unknown, never as failed.
- **Several processes** may work on one evaluation folder. Each takes designs no other process holds.
- **Raw evidence** of the reader stays in the evaluation folder, and results cite its digest. `--drop-evidence` keeps
  the digest only. An edited record, changed or missing evidence and a gap in the records are refused. Losing the
  newest records of a design leaves no gap: those steps are measured again and their earlier cost is gone, so keep the
  folder complete.

Except for `software`, the commands refuse to run inside a design or review session or on a folder inside a design
workspace.

## Read a result

`export` writes `<condition>/<key>.json` ([example](../examples/independent-evaluation/result.json), synthetic) and
`summary.json`. A document names its own key, digests, values and reason codes. It holds no path, no text of the
Project, no message of the reader and no other key.

| Status of a reading | Possible outcome |
| --- | --- |
| `MEASURED` | `PASS`, `FAIL`, or `UNKNOWN` when another requirement stays open |
| `PHYSICAL_VETO` | `FAIL`: the design cannot exist or work, for example two bodies overlap |
| `UNSUPPORTED`, `UNKNOWN`, `EXECUTION_ERROR` | `UNKNOWN` only |

`numerical` says how far a reading can be trusted. A focus position counts as `measured` when its pupil grids agree, or
when the profile has one grid only. Then `converged` is null. A position whose grids disagree counts as `unknown`.

`robust.counts` always adds up: passed, failed and unknown make the planned number of units. `pass_bounds` is the
smallest and largest yield the unknown units allow. With `min_passes` at 52 of 128, 52 passes with one unknown are a
`PASS`, 51 with one unknown are `UNKNOWN`, and 51 with none are a `FAIL`. `joint` joins the nominal target and the
yield of this one design. A design with the image quality and another with the yield never add up to a delivery.

For every unit, `original` is the sensor position as built and `compensated` is the best position within the travel,
with its shift, the worst field and direction, and whether the shift lies at the limit. `coverage` counts what was
measured. `cost` holds CPU time, elapsed time and bytes, repeated attempts included. CPU time is that of the
evaluating process and its ended child processes. A step that died with its process has no reading of its cost, so
`complete` is false. A shared evaluation shows its full cost in every document and counts once in `summary.json`.

`compare` pairs two conditions of the same designs unit by unit, for example 4 and 8 focus steps per side. The default
rule allows no changed decision, and needs 95% of the comparable best MTF values within 0.005. The nominal designs
must agree in their decisions, within 0.005 in MTF and within 0.01 in relative illumination. An unknown or missing
value leaves the comparison `UNRESOLVED`, unless the readings at hand already rule out agreement. `--policy` takes a
JSON file with other limits.

## Readers

A reader measures. It has `producer`, `identify(project, condition)`, `nominal(project, condition)` and `unit(project,
condition, index)`. Every reading is checked before it is written: a pass without an MTF, a failure without evidence,
a measured position without converged grids, or a focus position the condition does not allow is recorded as an
execution error. Projects for which `identify` returns the same `prescription` share a measurement, so it must differ
wherever a reading could.

The default reader uses the installed Engine and Kit. It loads each Project with the Engine and reports invalid
optical bodies as a physical veto. Polychromatic diffraction on one common sensor needs the Kit's common-plane imaging
study (`os_optics_kit.study.imaging`), a material release in the condition, and a measurement function, given as
`--measure MODULE:NAME`. Without the study or the release, a valid design is `UNSUPPORTED` with
`DIFFRACTION_UNAVAILABLE`. Without the function the reason is `MEASUREMENT_UNAVAILABLE`. The [MTF of a run](mtf.md)
normalizes each wavelength separately. It hides lateral colour, so it is not used instead.

Supply your own reader with `--reader MODULE:NAME`, a function called with the manifest's `producer`. The evaluation
records the name and the source file digest of the reader and of the measurement function. The function must be
defined at module level. An object with settings can state them as JSON in an attribute `configuration`, and a
measuring object must. Imported modules are not followed and the `producer` is what the evaluator declares, so state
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
