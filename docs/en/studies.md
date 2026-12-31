# Studies: plan, execute, aggregate, present

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/studies.md)

A sweep, a sensitivity or tolerance study and a set of candidate designs are many independent Engine evaluations.
The kit runs them in four steps that each read and write one study directory:

| Step | Writes | Command |
| --- | --- | --- |
| Plan | `study.json`, `plan.jsonl`, `requests/<id>.json` (every sample's Project, before any run), `patterns/` (the [pattern files](modulator.md) they bind) | `sweep` / `sensitivity` / `tolerance` with `--plan-only`, `study candidates ... --plan-only` |
| Execute | `samples/<id>/{project.json, run/, sample.json}`, `journal.jsonl` (no `run/` with `--evaluator session`, below) | `study run STUDY [--workers N]` |
| Aggregate | `table.csv`, `summary.json` (and the tool's own analysis, plots, report) | `study aggregate STUDY` |
| Present | figures, reports, comparisons, presentation material | `plot`, `report`, `compare`, `present` |

Without `--plan-only` a tool runs all steps in one call, through the same functions. Any step can start from the
files of the previous one: execute a plan written earlier, aggregate saved samples, present a saved study. Nothing
after the execution step runs the Engine. `os-optics-kit zoom SPEC.json --out DIR --study` writes the solved
configurations of a [zoom study](zoom.md) as a sweep study in `DIR/study` (parameter `efl_mm`) and executes it, so
the commands below apply to it too.

A finished study of a Project that belongs to a requirement is recorded in the design tree as one node, never one
node per sample: the command's output names it under `node`
([finished runs become nodes](design-tree.md#finished-runs-become-nodes)).

### Choose a study

- Plan [grouped physical errors](physical-tolerances.md), [lock focus by unit and condition](locked-focus.md)
  and [compare paired units or an independent holdout](paired-tolerance.md).
- Use [group interventions](sensitivity-interventions.md) to investigate failures. Use a
  [thermal study](thermal-study.md) to check material ranges, expansion and focus drift.
- A [constraint policy](constraint-policy.md) assigns manufacturing checks to diagnosis, search or final acceptance.

### Study a Project with configurations

A sweep, sensitivity or tolerance study evaluates one configuration. Name it in the spec with
`"configuration": "wide"`; every sample is the Project in that configuration with the sample's change. Without it the
spec is refused before any run (`CONFIGURATION_REQUIRED`, or `CONFIGURATION_UNKNOWN` for an id the Project does not
declare; both list the ids). To compare configurations, run the same spec once for each. The runs of
`os-optics project run` in two configurations compare directly:

```bash
os-optics-kit compare run/configurations/wide run/configurations/tele --project zoom.json --out cmp
```

## Run a study with several workers

```bash
os-optics project example --kind focus > project.json
os-optics-kit sweep sweep.json --base project.json --out study --workers 4
```

`sweep.json` is a sweep spec over that Project: `os-optics-kit skills show sweep` prints one, and
[Sweep the lens spacing](workflows.md#2-sweep-the-lens-spacing) explains its keys.

`--workers 4` starts four worker processes once; each imports the Engine once and then evaluates samples until the
study is done. The results equal the serial run: `table.csv` and `summary.json` list the samples in plan order with
the same values and result hashes; only `seconds`, the `timing` of each record, the worker that ran it and the
execution block of `study.json` differ. `--workers auto` estimates the elapsed time from the number of samples to
run and their run time. With `--resume` that is the median `timing.run_s` of the study's completed samples. A new
study runs its first samples one at a time and measures them, usually two: the longest one is left out, because it
includes the one-time start-up. As soon as worker processes (about 4 s of start-up each) would save at least 10 %
of the time for the rest, at most 4 of them take over; otherwise the study stays serial, and `auto` looks again
after every sample. `study.json` `execution.workers_choice` records the figures (`seconds_per_sample`,
`seconds_per_sample_source`, `measured_samples`, the `samples` left at the choice). The estimate counts every
worker at the serial per-sample speed, and the start-up (4 s) per worker is a fixed estimate. Each worker counts
with the peak memory of the measured samples, at least 150 MiB, and together they take at most 80 % of the free
memory. The measurements below show slower workers, so `auto` can overrate a larger count. With `--scheduler serial`,
`--workers auto` runs serially.

Each worker uses one numerical-library thread (`OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS`), so
workers x threads stay within the logical CPUs; more workers than CPUs are refused. Before the workers start, the
command obtains the catalog release each Project pins, so a study that runs serially also runs with workers.
`--time-limit-s` and `--max-memory-mib` bound every evaluation: the Engine's run monitor reads them at its
checkpoints (each phase change and inside long phases) and stops the run there; a worker still busy five seconds
after its time limit is terminated (for a compensated tolerance sample, which makes up to
`compensation.max_evaluations + 2` Engine runs, after that many time limits). Either way the sample is recorded
`CANCELLED` with error code `RUN_STOPPED` and the cause (`TIME_LIMIT`, `MEMORY_LIMIT`) as problem code. The serial
scheduler has no other preemption.

## Read command and sample results

To inspect existing files, use `os-optics-kit study status study`, then `os-optics-kit summary RUN`
and `os-optics-kit view RUN --once` for a saved sample's run directory. Each command reports its own
`exit_code`. A saved run does not establish the exit code of the process that created it.

- **Study.** `progress` and `execution.state` describe the batch. `states` counts jobs, `by_execution` counts
  recorded Engine executions and `outcomes` counts sample requirement outcomes. A job can be `COMPLETED`
  with `RUN_REFUSED`, outcome `ERROR` and no run directory. Inspect `refusals.shown` and the full
  `error.problems` in `samples/<sample_id>/sample.json`. The compact execution counter `execution.refused`
  counts planner refusals in that execution. `refusals.total` includes planner and Engine refusals across
  the current sample records, including reused ones. A missing `run_dir`
  alone says nothing about refusal, since the session evaluator can succeed without saving a run.
  A sweep or candidate study in which every sample ended in `ERROR` evaluated nothing: its status is `NO_RESULT`
  (exit 4), and `no_result` counts the error codes and shows the first sample's error.
- **Samples.** Candidate output reports refusals across the entire study, including samples beyond the first
  ten rows. `table.csv` and `summary.json` keep each row's `state`, `refused`, `execution_outcome`, target
  statuses and assessments, and `observation_power_states` by plane ID. The command's
  `observations_by_power_state` counts planes across samples. Older records can identify only planes
  referenced by targets that kept a power state. Missing evidence contributes no count.
- **Run.** `summary` exits according to declared requirements and execution. For example, three met geometry
  targets can give `requirement_outcome: PASS` and exit 0 while `status` and an observation's `quantity_state`
  are `OUT_OF_MODEL_SCOPE`. Read `notices` and the named targets' or planes' messages and issue codes.
  If an older run has no execution record, `summary` exits 3 with `EXECUTION_NOT_RECORDED`. It preserves
  the target assessments but reports `UNKNOWN` when all targets were met or none were declared.
  For power in watts, check `power_complete` and the reported bounds. If the upper bound is missing or null,
  do not infer transmittance. `untraced_power_W` and the optional `untraced_power_parts` are diagnostics.
  Contributions can overlap and exceed input power. Never add the diagnostic to traced power or use it as
  a loss. A conserved system ledger does not establish that plane power is known.
- **Viewer.** `view --once` can exit 0 with `scene_available: true` for an uncomputed preview or a partial
  run. Check `snapshot.result_mode`, `execution`, `target_summary`, `quantities` and `notices` inside the snapshot
  before using its numbers.

## Interrupt, inspect and resume

```bash
os-optics-kit sweep sweep.json --base project.json --out study --plan-only
os-optics-kit study run study --workers 2      # Ctrl-C midway: exit 130, running sample CANCELLED, rest NOT_RUN
os-optics-kit study status study               # states, execution, last journal events
os-optics-kit study run study --resume         # runs only the samples without a completed record
```

Ctrl-C stops the whole study with any number of workers: the running samples are cancelled, no other sample
starts, `study.json` `execution.state` becomes `CANCELLED` and the command exits 130 with a `next` command that
resumes it. One execution owns a study directory at a time (`owner.json`, removed when it ends; `owner.lock`,
which stays, lets one process at a time take ownership): while the first one's process runs, a second `study run`,
a planning command and `study aggregate` on that directory are refused with `STUDY_RUNNING`, and `study status`
reports `RUNNING` only while that process runs (`INTERRUPTED` once it ended without finishing; a resume takes the
study over). A study directory on a file system without file locks is refused with `STUDY_LOCK_UNAVAILABLE`: use a
directory on a local disk.

Every sample record carries a job `state` next to its requirement outcome: `COMPLETED` (the Engine returned a
result or refused the design), `REFUSED` (the planner could not build the sample), `FAILED`, `CANCELLED` (a limit
or a cancellation stopped it) or `NOT_RUN`, and the `evaluator` that produced it. A resume keeps every record whose
request is unchanged, that completed and that the same evaluator produced; it reads back a run directory that
finished without its record (the default evaluator only: another evaluator's record holds more than its run, so
such a sample runs again), and runs the rest. `journal.jsonl` records which samples were reused and which ran.
An evaluator is identified by its `module:function` name. A function passed from Python that has no such name (a
lambda, a nested function) has no identity: a resume runs its samples again, and `study status` says so in
`resume_note`.
A request is identified by the SHA-256 of its Project, selected targets, requested outputs and seed (and, for a
compensated tolerance sample, the objective, compensators and solver settings of its compensation): rerunning a
tool with `--resume` and a changed spec runs exactly the samples whose request changed (a kept record takes the
labels of the new plan), and a larger tolerance `--samples` with the same seed keeps the samples already run.
The shipped tools draw every random value while planning (tolerance: from its spec `seed`, into each sample's
Project), so the `seed` of their requests is null; an evaluator that draws its own random numbers takes a request
seed from `sample_seed(study_seed, sample_id)`, which does not depend on execution order.
`study run`, with or without `--resume`, refuses a study planned with another Engine build or catalog release
(`STUDY_IDENTITY_CHANGED` names the field): plan it again with its planning command and `--overwrite`.

Planning copies the modulator pattern files a Project binds from the Project's folder into `patterns/`, and each
evaluation puts them beside its sample's `project.json`, so every sample can be checked and run where it is. A
sample whose file is missing, or has another SHA-256 than its Project states, is recorded as `REFUSED` with
`MODULATOR_PATTERN_MISSING` or `MODULATOR_PATTERN_HASH_MISMATCH`, naming the file and the folder. Restore the file and
repeat the planning command with `--resume`.

A resume checks the on-disk request against the plan even when a result exists. Built-in evaluators also
check the sample's `project.json` against the request and any surviving record's file digest. For a saved
`run_project` result, the reader verifies the Engine manifest, matches the Project and Engine build, and compares the
result identity, outcome and targets with the sample record. A solved compensation also needs a verified compensated
run. Missing or corrupt evidence reruns that sample. Session records, explicit `run_directory: false`, refusals and
custom evaluators retain their own reuse rules. Session attachments are verified separately by `--keep-runs`.

## Account for study and external work

```bash
os-optics-kit study budget study --quota-core-min 30 --reserve-core-min 4
os-optics-kit study budget --receipt serial.csv --quota-exclusive-min 10
```

The first command reads a stopped study. Each attempt contributes the worker's elapsed evaluation seconds
divided by 60 as core-minute equivalents. This includes inner compensation trials once and excludes queueing
and worker startup. It measures occupancy, which can differ from CPU time on a multithreaded worker.
The journal preserves costs of failed attempts, retries and extra full runs under `--keep-runs`. Reusing a
result adds no cost. For older journals, `worker.legacy_run_times` counts durations recovered from the
surviving sample and its latest kept run. Gaps in attempt numbers count toward `worker.unmetered`.
Only measured attempts contribute minutes, so a third attempt alone leaves two unknown costs.

The second command reads a serial CSV. For example, save this as `serial.csv`.

```csv
code,category,start,end,exit,wall_s,cpu_s
batch,wrapper,2025-01-01T10:00:00Z,2025-01-01T10:02:00Z,1,120,
check,native,2025-01-01T10:00:30Z,2025-01-01T10:01:30Z,1,60,
report,workflow,2025-01-01T10:02:00Z,2025-01-01T10:02:10Z,0,10,6
```

The failed check occupied the exclusive resource for one minute. The wrapper adds nothing. The report
used 0.1 core-minutes. Use `workflow` for independent process CPU seconds only. A `preparation` entry
contributes only a recorded `cpu_s`. `native` (also `ZOS`) uses `wall_s`. Give timestamps with UTC offsets.
The reader rejects overlap on the single exclusive resource, including work started before a running job ends.

Combine a study and repeated `--receipt FILE` arguments. A JSON job receipt uses the same fields, defaulting
to `native`. Set `attempt` to a positive integer (default 1) and preserve `code` and `request_hash` across
retries. The hash is the job producer's SHA-256 over its inputs and settings. Duplicate snapshots of one
attempt count once. Supply the preceding JSON receipt when a retry carries `previous_record_sha256`.
The reader checks the preceding file's bytes. A CSV digest alone cannot verify that link. Missing links and
gaps in attempt numbers starting at 1 appear under `unchecked_predecessors`.
`--check-resume CODE SHA256` refuses changed or absent input digests. A receipt's file
hash alone cannot establish matching inputs. The check reports `WAIT`, `RETRY` or `CHECK_OUTPUTS`. Verify
the saved outputs with their producer before reuse. No command in a receipt is executed.

`core` combines worker equivalents with workflow CPU. `exclusive` reports independent wall minutes.
Both distinguish `booked_min` from `reserved_min`. Only their sum, `accounted_min`, reduces the caller's
optional quota. `--reserve-exclusive-min` reserves exclusive minutes. These are read-only accounting checks.
The command exits 0 for a report, 1 for a quota overrun, 2 for outstanding jobs, unchecked predecessors or
unmetered worker attempts, and 4 for refused input. The Python entry is `os_optics_kit.study.study_budget`.

## Read progress and results

`study status` reports `progress` (`NOT_RUN`: no sample has a result; `PARTIAL`; `EXECUTED`) and the `next`
command. The commands that read a saved study (`study aggregate`, `plot sweep`, `report`, `compare`, `present`)
refuse one that has nothing to read with exit 4 and that command as `next`:

| Error | The study | `next` |
| --- | --- | --- |
| `STUDY_NOT_RUN` | was planned (`--plan-only`) and never executed, or cancelled before its first sample | `study run DIR` (`--resume` once a sample has a record) |
| `STUDY_INCOMPLETE` | was executed in part (interrupted, cancelled, or planned again since) and not aggregated since | `study run DIR --resume`; or `study aggregate DIR` for a table of what ran |
| `STUDY_NOT_AGGREGATED` | has a result for every sample but no `summary.json` | `study aggregate DIR` |
| `STUDY_RUNNING` | is being executed | wait for it, or stop it |

`study aggregate` of a study executed in part writes the table with the other samples as `NOT_RUN` rows and exits 2
with status `INCOMPLETE`, the planning tool's status as `analysis_status`, the samples `without_result` and the
`--resume` command; the other readers accept that table until the plan changes or another execution starts.
`present build` reports these codes on the assets that use the study. A failed, refused, time- or memory-limited
or `stop_on`-stopped sample counts as a result.

## Physical error groups

Use [physical groups](physical-tolerances.md) for shared material properties, a radial decentring limit
or a combined surface PV budget. `tolerance SPEC --replay-samples SOURCE --out NEW` applies the saved
errors to a compatible design without drawing. The default independent sampler keeps its sequence and
file format.

## Tolerance studies with compensation

A tolerance spec may declare `compensation`: compensators (each a set of edit ops with `"$value"`, a unit, a nominal
and bounds) and an objective over the study's targets. For every sample the tool runs the as-built Project, solves
the compensator offsets that minimise the objective within their bounds, and runs the compensated Project. The case
[expansion-focus](../../cases/expansion-focus) refocuses its focus plane:

```bash
os-optics-kit cases copy expansion-focus --dest .
cd expansion-focus
os-optics-kit tolerance studies/tolerance_expander_refocus.json --out refocus
os-optics-kit tolerance studies/tolerance_expander_refocus.json --out refocus-plan --plan-only
os-optics-kit study run refocus-plan --evaluator os_optics_kit.study.compensation:run_compensated
```

Each sample keeps its as-built record, and `table.csv` adds the compensated result (`compensated:*` columns) and
the solve (`compensation:*`, `compensator:*`). `counts`, the target distributions and the exit code are the as-built
outcomes; the `compensation` block of stdout and `summary.json` holds the as-built and compensated counts and the
`states` of the solves: `SOLVED`; `FAILED` with a reason (`NOT_CONVERGED`, `BOUNDS_HIT`, `WORSE_THAN_AS_BUILT`, ...),
the sample keeping its as-built result; or `NOT_EVALUATED`. Before any run the compensator ops are applied at
offset 0 and at both bounds; a spec that fails is refused (`SPEC_INVALID`, `NOMINAL_MISMATCH`,
`COMPENSATOR_OVERLAP`) and no study is written. `--no-compensation` runs the same samples as built only.

Each line search takes parabolic steps inside a bracket, with golden-section steps where one does not help. The study
records the method; `"line_search": "golden"` in `compensation` gives the golden-section search of earlier versions,
which takes about three times as many runs. `--resume` keeps the method a study was recorded with.

The solves run in the evaluator `os_optics_kit.study.compensation:run_compensated`, which `study.json` records.
`study run` and `tolerance SPEC --resume` use the recorded one, the `next` command that `--plan-only` prints names it,
and another one is refused before anything is written (`EVALUATOR_MISMATCH`). With `--evaluator session` the solves
run in `os_optics_kit.study.compensation:run_compensated_session`, which evaluates every as-built, solver and
compensated Project with the [session evaluator](#session-evaluator-and-kept-runs). A sample record that another
evaluator wrote, for example one from before studies recorded theirs, is reported `NOT_EVALUATED`
(`COMPENSATION_NOT_RUN`). The spec keys, the solver, the checks and the number of runs:
`os-optics-kit skills show tolerance compensation.md`.

A spec may state its own goal, `"yield_goal": {"pass_fraction": 0.9, "stage": "as_built"}` (`stage` `as_built`, the
default, or `compensated`, which needs compensation). It is checked before any run (`SPEC_INVALID`) and recorded in
`summary.json` and stdout as `yield_goal`; the study judges nothing by it, and its counts and exit code do not change.
Marking a design delivered compares it with the goal of the requirement's first tolerance study
([What changed in the criteria](design-tree.md#what-changed-in-the-criteria)).

A top-level spec key that the tool does not read (a misspelt `"yield_target"`, or a key of another tool) has no
effect. It is not refused, so a spec that carries notes of its own still runs, but `os-optics-kit tolerance` names it
in one `{"warning": {"code": "SPEC_UNKNOWN_KEYS", "unknown": [...], "known": [...]}}` line on stderr and in
`spec_warnings` on stdout. `os-optics-kit sweep` and `os-optics-kit sensitivity` do the same for their own keys (a
`--intervene` spec of `sensitivity` refuses an unknown key instead). Check that warning before reading the study's
results.

To select focus once per unit and object distance, see [Focus and acceptance by condition](locked-focus.md).
The optional `conditions` mode keeps optical and assembly verdicts separate and uses a separate run budget per
condition.

## Tolerance report

`os-optics-kit export tolerance-report` reads a finished tolerance study, and optionally a sensitivity study of the
same base Project. From them it writes a tolerance budget, the Monte Carlo yield and the compensators. It reads only
study files and needs no Engine. Continuing the example above:

```bash
os-optics-kit sensitivity studies/sensitivity_expander.json --out sens
os-optics-kit export tolerance-report --tolerance refocus --sensitivity sens --out refocus-report
```

`refocus-report/` holds `tolerance-report.json`, `tolerance-report.md` and `loss-log.json`. The loss log has the same
schema as `export zmx`. For each target of the tolerance study the report gives:

- **Tolerance** `T`: the largest offset the parameter's distribution allows, max(|low|, |high|) of its bounds. That is
  `a` for uniform(-a, a) and `k` sigma for a normal truncated at ±k sigma.
- **Sensitivity** `S`: the sensitivity study's derivative of the target at nominal. Parameters are matched by name.
  The report never estimates a derivative: a parameter missing from the sensitivity study has a null contribution,
  with the reason.
- **Contribution** `|S × T|`, with the tolerance converted to the sensitivity parameter's unit. A decentre or tilt of
  a centred lens has a first derivative near zero, which the sensitivity study flags `NEAR_EXTREMUM`. Its contribution
  is `|S × T| + |C| T² / 2` with the study's second difference `C`, which the note of the row states.
- **RSS total** `sqrt(Σ contribution²)`, and each parameter's **RSS share** `contribution² / Σ contribution²`.
- **Margin** `B`: the distance from the target's nominal value to its nearest bound. Only an exact nominal value
  gives a margin. The kit's exact-value rule is applied to the nominal sample record. A `BOUNDED`,
  `QUANTITY_UNKNOWN`, `OUTSIDE_MODEL`, `UNDECIDED` or `NO_VALUE` value gives no margin, RSS / margin or inverse
  tolerance. `nominal_value_kind` names the kind and `NOMINAL_NOT_EXACT` logs it. Without the record the kind is
  read from the `summary.json` copy, which cannot show a value is exact: `UNVERIFIED`, and no margin.
- **Inverse tolerance** `sqrt(share) × B / |S|`: the tolerance at which the parameter alone uses that share of
  `B²`. With a second difference it is the `T` whose contribution is `sqrt(share) × B`. The share defaults to 1/N for
  the N parameters that have a contribution; `--share` sets it.

A sensitivity study run with `"value_use": "reported"` may difference non-exact values. Such a derivative gives no
contribution (`SENSITIVITY_NOT_EXACT`).

The yield is PASS samples / samples, as built and, with compensation, compensated. Each yield has a Wilson 95 %
score interval, `(p + z²/2n ± z sqrt(p(1 − p)/n + z²/4n²)) / (1 + z²/n)` with z = 1.959963984540054. The budget leaves
the compensators out, and the report says so beside its numbers: compare it with the as-built yield.

Every parameter is either bound to an element, a surface and a manufacturing field, or listed `PARAM_UNBOUND`. A
spec can state `"binds": {"element": "L2", "surface": null, "field": "axial"}` for a parameter or a compensator.
Otherwise the binding is inferred from unambiguous ops: a `set_optical_model_value` path such as
`/surfaces/1/radius_mm` gives field `R` of the second surface, and a `transform` of one element along or about one of
its own axes gives `axial`, `decentre_x`, `decentre_y`, `tilt_x`, `tilt_y` or `roll`. A surface of a lens record is
bound to the member that holds it, for example element `OBJ/L1`, and so is a `transform_member` that tilts or moves
it. `TOLERANCE_NOT_SIMULATED` lists two kinds of effect:

- effects the Engine cannot simulate: surface form error and glass homogeneity;
- fields of the Project's elements that no parameter perturbed: radii, vertex positions, decentres, tilts, axial
  positions, and index and Abbe grades.

A sensitivity study of another base Project, a parameter that perturbs something else under the same name, an
incompatible unit, or a `--zero-tolerance` study gives a `REFUSED` entry and exit 1. The three files are still
written, with the refused quantities null. Invalid input exits 4 and writes nothing; that includes yield counts
that are not integers with 0 ≤ numerator ≤ denominator (`STUDY_INVALID`). Details:
`os-optics-kit skills show export tolerance-report.md`.

## Candidate designs and external search code

```bash
os-optics-kit study candidates a.json b.json c.json --out cand --targets spot_radius --workers 2
os-optics-kit compare cand
```

Each Project file is one sample (`param:candidate` = its position, label `candidate` = its file name without
`.json`). An optimiser keeps its own sequential steps and hands each independent batch to the executor. This
script evaluates the Projects `a.json` and `b.json` in two worker processes and prints each sample's outcome
and target values:

```python
import json
from pathlib import Path

from os_optics_kit.study import collect_records, execute_study, make_request, plan_study, study_header


def evaluate(documents, study_dir, workers=2):
    requests = [make_request(f"s{i:04d}", document, selected_targets=["spot_radius"])
                for i, document in enumerate(documents, start=1)]
    plan_study(study_dir, study_header("my-search.batch"), requests)
    execute_study(study_dir, workers=workers)
    return collect_records(study_dir)  # [(plan entry, record)] in plan order


if __name__ == "__main__":
    batch = [json.loads(Path(name).read_text(encoding="utf-8")) for name in ("a.json", "b.json")]
    for entry, record in evaluate(batch, "batch-01"):
        print(entry["sample_id"], record["outcome"], {t["id"]: t["value"] for t in record["targets"]})
```

With more than one worker the executor starts worker processes that import the calling script: keep the calls
under `if __name__ == "__main__":`. Without it no worker process starts: a given count records every sample as
failed, and `workers="auto"` runs a new study in the calling process. Give each batch a new study directory:
`execute_study` refuses a directory whose samples already ran (`STUDY_STARTED`) unless it is called with
`resume=True`. The evaluator (one Engine run per request) and the scheduler are parameters of `execute_study`; a
caller may pass its own function `f(request, sample_dir, limits) -> record`. A scheduler object that was cancelled
(`cancel()`, or Ctrl-C during its run) runs nothing until its `reset()`: resume with a new scheduler, or with the same
one after `reset()`.

An optimiser whose next step depends on the last result (a Newton or least-squares iteration, a line search)
evaluates one design per call instead: the [evaluation adapter](evaluation-adapter.md)
(`os_optics_kit.study.evaluation_adapter`) turns a Project into a function of named, bounded variables and returns a
fixed-length vector of objective and constraint residuals, with every value, margin and reason behind it. Hand only
the independent batches to the executor.

## Session evaluator and kept runs

By default every sample is one complete Engine run (`run_optical_project`), written to `samples/<id>/run`: the
evaluator `run_project`. `--evaluator session` on `sweep`, `sensitivity`, `tolerance` and `study candidates` (with
`--plan-only`, `study run` then uses it) evaluates the samples with one Engine `EvaluationSession` per worker
process instead, and asks it only for what the requirement outcomes need:

```bash
os-optics-kit sweep sweep.json --base project.json --out study --evaluator session
os-optics-kit sweep sweep.json --base project.json --out study --evaluator session --keep-runs best
os-optics project verify study/samples/s0002/run      # the kept run of the best sample
```

The following describes the default session behavior. To limit the extra work, see
[automatic extension limits](#automatic-extension-limits).

- **What is computed.** The outputs `requirements` and `solid_check` (and `surface_exposures` for a design that
  states a power rating): the targets' values and assessments, the model scope and the optical-solid check. A
  target that the Engine reports `CAPABILITY_NOT_COMPUTED` extends the same evaluation with `plane_bounds`, then
  with everything (`complete`); the record lists them under `evaluation.extended`. Every other capability is not
  computed: the record's `evaluation.not_computed` lists them (typically `power_ledger`, `untraced_light`,
  `plane_bounds`, `beam_pairs`, `record`, `view`), and `summary.json` has an `evaluation` block with their union
  and what that means. No `run/` directory, ray data, plots of a run or `project verify` exist for a session sample.
- **The same record.** A record is built through the same summary as a run's (`summarize_results`, then
  `sample_from_summary`), and its project, input and Engine-build hashes come from the evaluation's identity, so
  they equal the run's. Its `result_hash` is the hash of the selective result, not of a complete run. The table
  columns `result_hash`, `run_dir`, `seconds` and `execution` (and their `compensated:*` forms) and
  `budgets_exhausted` and `observation_power_states` depend on the evaluator. A session that skips
  `plane_bounds` can report `NOT_COMPUTED` for plane power even when the geometry targets are met.
  Every other column, the outcome counts and the analysis are equal.
  `budgets_exhausted` lists only budgets that a computed part exhausted: when only a capability in
  `evaluation.not_computed` exhausted one under `run_project` (untraced-light probes that stop at
  `max_trace_steps`, say), the session cell is empty, and that says nothing about the budget. `execution_outcome`
  is equal, because an execution is `PARTIAL` only when the primary trace, which both evaluators compute, exhausted
  a budget. A target's plane power bound `power_upper_bound_W` (in the records and `summary.json`) is null under
  `session` unless `plane_bounds` was computed. `python scripts/check_session_parity.py --out DIR` checks this for
  every requirement-based study spec of the case library, with exact equality (the exhausted budgets on the
  records, without those only a not-computed capability exhausted), and `--aspheric-tolerance` runs
  `tests/data/tolerance_aspheric_64.json`.
- **Safe fallbacks.** A design whose optical solids are invalid (overlapping lenses, say) is evaluated as
  `run_project` would, without writing a run: the record is the same `RUN_REFUSED` refusal and its
  `evaluation.fallback` names `run_optical_project`. A refused Project, a stop at a time or memory limit and
  Ctrl-C give the shapes `run_project` gives (`PROJECT_REFUSED`, `RUN_STOPPED`, exit 130). An unexpected Engine
  exception is recorded as `ENGINE_EXCEPTION` and the worker starts a new session; so does a memory-limit stop.
- **One evaluator per study.** The evaluator mode is part of the study identity. `study run` and a planning
  command with `--resume` use the recorded one when no `--evaluator` is given, and refuse the other one
  (`STUDY_IDENTITY_CHANGED`, with `saved_evaluator` and `given_evaluator`): records of the two are not
  interchangeable. Plan again with `--overwrite` to change it. A `run_project` study's files are unchanged.

`--keep-runs none|failed|best|all` makes complete, verified runs for chosen samples of a session study after it
executed, with `run_project`, one after another in the command's process: `none` (the default) keeps none;
`failed` the samples whose outcome is `FAIL`, `OUT_OF_MODEL` or `UNKNOWN`; `best` the sweep's best sample, or the
nominal `s0000` of a sensitivity or tolerance study (a candidate study has none and refuses it); `all` every
completed sample. Each kept run is read back as `os-optics project verify` reads it and compared with the session
record: the record keeps its own numbers and gains `run_dir` and `kept_run` (`result_hash`, `verified`, `agrees`,
the first `differences`, `seconds`; `state` `FAILED` with the `error` when the run was refused or stopped).
`study.json` `kept_runs` counts them (`agree`, `disagree`, `failed`). A resume checks the kept runs again: a run that
no longer verifies or is not the one its record names is made again (`kept_run_replaced` in the journal), one that
does is kept (`kept_run_reused`), and a narrower rule removes the runs it no longer chooses. `run_project` writes
every run itself: it accepts only `--keep-runs all` (`BAD_ARGUMENT` otherwise).

### Automatic extension limits

To control how far a study goes when a target reports `CAPABILITY_NOT_COMPUTED`, set `--session-scope` on the
planning command. This selects the session evaluator. For example, `study candidates` can compare designs with
no optional extensions.

```bash
os-optics-kit study candidates project.json --out quick-study --session-scope minimal
```

| Scope | Allowed automatic work for an undecided target |
| --- | --- |
| `minimal` | Stop at the study's required outputs and retain the undecided target. |
| `plane_bounds` | Allow bounds on plane power, including the power ledger and probes for untraced light. |
| `complete` | Allow those bounds and, only if needed, complete evaluation. |

In Python, pass `outputs={"session_scope": "minimal"}` to the study runner or to `make_request` for use with
`run_session`. Each policy retains all declared targets (including potential objective and constraint columns),
their dependencies, the solid check and any rated exposures. A target's own metric may already require
`plane_bounds`. Time and memory limits still apply. With any explicit policy an invalid solid returns its
structured findings directly from the evaluation. Separate `--keep-runs` requests can still generate full runs.

A sample's `evaluation` lists the policy, capabilities, actual extensions and capabilities left out.
For each completed evaluation or extension, `evaluation.steps` separates the work executed from products reused.
`unresolved_targets` names targets still missing a computation. A completed sample can therefore have an
`UNKNOWN` outcome and a complete run may settle it differently. The summary lists the union of those target IDs.
`study run` uses the saved requests. Planning again with `--resume` inherits the scope when omitted. Changing
the scope changes each affected request hash, so those samples run again.

Measured on a shared Linux server (16 logical CPUs, other jobs running: the 1-minute load average is given) with
os-optics 0.15.0 and catalog release 2026-10-28.1. The beam-expander sweep (12 samples,
`cases/beam-expander/studies/beam_expander_l2_sweep.json` on the swapped-L2 base, `--workers 1`) ran five interleaved
rounds of the `sweep` command with each evaluator; the values are the medians:

| Evaluator | Command s | Execution s | Median `timing.run_s` | Study directory | Load |
| --- | --- | --- | --- | --- | --- |
| `run_project` | 6.92 | 3.14 | 0.255 s | 7.3 MB | 19-37 |
| `session` | 5.10 | 1.42 | 0.108 s | 0.18 MB | 19-37 |

With os-optics 0.15.0 the session evaluated each sample 2.4 times faster and the execution step 2.2 times faster;
the command, which also starts Python, imports the Engine, checks the catalog and aggregates, 1.4 times. Engine
changes after 0.15.0 make the session faster than this. With os-optics 0.15.0, one run of
`python scripts/check_session_parity.py` (load 20-34; tolerance specs at 8 samples) gave execution times from
1.2 times faster (`tolerance_expander_refocus.json`, 7.3 against 8.9 s) to 5.5 times
(`sensitivity_imaging.json`, 3.5 against 19.5 s), with equal results for all 13 specs.
On os-optics 0.15.0 the aspheric tolerance study `tests/data/tolerance_aspheric_64.json` (64 samples and the
nominal, nine spot targets) ran with `session` in 281 s of execution with one worker and 142 s with four, every
target value exact; the machine was busy (load 31-65; the one-worker command got 46 % of a CPU), so these are not
the times of an idle machine. One complete `run_project` run of this lens took 364 s on os-optics 0.15.0
(load 8-19), 361 s of it in the untraced-light analysis.

The gain is the part of a complete run that the requirements do not read (on these designs the untraced-light
analysis, the power ledger and the run files), so it depends on the design: measure a pilot with both evaluators.
A kept run costs one complete run.

## When parallel runs pay

A worker costs its start-up once (spawn and Engine import). The table is one run per worker count of
`python scripts/bench_study.py --workers 1,2,4 --samples 48` on a Windows desktop with 12 logical CPUs and
os-optics 0.13.0:

| Design (48 samples) | Workers | Command s | Execution s | Samples/s | Speed-up | Worker start-up s | Peak memory MiB | Same results |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| expander, 3 thin lenses (0.20 s/sample) | 1 | 13.63 | 9.56 | 5.02 | 1.0 | - | 157 | yes |
| | 2 | 12.58 | 8.59 | 5.59 | 1.11 | 3.19-3.21 | 443 | yes |
| | 4 | 11.12 | 7.16 | 6.71 | 1.34 | 3.41-3.52 | 731 | yes |
| relay, 12 thin lenses, 13 planes (0.43 s/sample) | 1 | 24.83 | 20.45 | 2.35 | 1.0 | - | 168 | yes |
| | 2 | 19.43 | 15.05 | 3.19 | 1.36 | 3.31-3.40 | 465 | yes |
| | 4 | 15.15 | 10.89 | 4.41 | 1.88 | 3.46-3.57 | 768 | yes |

"Command" includes starting Python and importing the Engine in the command's own process (about 4 s); the
speed-up compares execution times. Each worker adds 3.2-3.6 s of start-up and 143-150 MiB. After start-up,
each of two workers ran samples at about 90 % of the serial per-sample speed, and each of four at about two
thirds. Studies of a few dozen sub-second samples gain little; heavier samples and larger studies gain more.
Results were identical for every worker count.

Time a small pilot first (`study candidates` on two designs; `timing.run_s` and `timing.phase_seconds` of each
record), then choose the worker count; `os-optics-kit study bench` measures the machine at hand (worker counts
1, 2 and 4, up to its logical CPUs).
