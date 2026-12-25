# Optimization

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/optimize.md)

`os-optics-kit optimize` refines the continuous parameters of one Project within bounds. A JSON spec names the
variables (edit ops with a `"$value"`), the quantities to drive toward goals and the limits a candidate must hold.
A bounded local solver from SciPy (trust-region reflective least squares, or SLSQP) chooses the candidates; the
engine evaluates each one on a single `os_optics.local.EvaluationSession` through the
[evaluation adapter](evaluation-adapter.md). The command writes every evaluation to a history, the best feasible
Project, and a result that states why the search stopped, which limits hold the design back and which field is worst.

The optional [route policy](constraint-policy.md) identifies the sources of terms, selects which ones affect
the search and records how the winning candidate was chosen.

## Run

The worked example is the beam expander of [interop-optimization](../../cases/interop-optimization): move L2 to
collimate the 532 nm beam.

```bash
os-optics-kit cases copy interop-optimization --dest .
cd interop-optimization
os-optics-kit optimize studies/optimize-expander.json --out opt
os-optics-kit optimize studies/optimize-expander.json --out opt-slsqp --method slsqp
os-optics-kit optimize studies/optimize-expander-infeasible.json --out strict
```

Options: `--method trf|slsqp`, `--max-evaluations N` and `--workers N` override the spec's `solver`; `--overwrite`
replaces the files of an earlier run in `--out` (a new or empty directory otherwise). SciPy and numpy come with
os-optics.

## The spec

```json
{
  "schema": "os-optics-kit.optimize-spec", "schema_version": 1,
  "description": "Collimate the expander: move L2 along the axis",
  "project": "../project.json",
  "variables": [
    {"name": "separation", "unit": "mm", "bounds": [150, 250], "scale": 1.0,
     "ops": [{"op": "set_component_pose", "instance_id": "L2",
              "position_mm": [{"$value": {"offset": 100.0}}, 0.0, 50.0]}]}
  ],
  "objectives": [{"name": "divergence", "source": {"target": "collimated"}, "goal": 0.0, "scale": 1e-4}],
  "constraints": [{"name": "collimated", "source": {"target": "collimated"}, "maximum": 1e-3, "scale": 1e-4}],
  "solver": {"method": "trf", "max_evaluations": 120,
             "tolerances": {"ftol": 1e-12, "xtol": 1e-12, "gtol": 1e-12}, "diff_step": 1e-3}
}
```

| Field | Meaning |
| --- | --- |
| `project` | the base Project: a path relative to the spec, or the Project object; `configuration` names the state of a Project with configurations (flattened first) |
| `variables[]` | `name`, `unit`, `ops` (edit ops of `os-optics-kit edit`, `"$value"` = the value; `{"$value": {"offset", "scale"}}` writes `offset + scale * value`), `bounds`, `nominal` (omitted: read from the field the ops write in the base Project, 0 for `transform`), `scale` (the variable's step unit, default 1) |
| `objectives[]` | `name`, `source`, `goal`, `scale`, `weight`: residual `sqrt(weight) * (value - goal) / scale` |
| `constraints[]` | `name`, `source`, `minimum` and/or `maximum`, `scale`: `margin` is the scaled distance to the nearest limit, positive inside |
| `aggregation`, `value_use`, `imaging`, `invalid_residual` | as in the evaluation adapter |
| `ray_loss` | `infeasible` (default) or `report`: what lost pupil rays mean |
| `active_margin` | a constraint is active when its \|margin\| is at most this (default 1e-3) |
| `solver` | `method` (`trf`, `slsqp`), `max_evaluations` (default 200), `max_iterations`, `tolerances` (`ftol`, `xtol`, `gtol`; default 1e-8), `diff_step` (default 1e-3 variable scales), `difference` (`central`, `forward`), `x_scale` (`variables`, `jac`), `workers` (default 1; see [Parallel probes](#parallel-probes)), `lagged` (`sources`, `refresh_every`; see [Expensive constraint sources](#expensive-constraint-sources)) |
| `verify` | `ops` and `imaging` applied to the best Project for a second check (for example denser pupil sampling), `tolerances` (`relative` 1e-9, `absolute` 1e-12) of the reproduction |
| `geometry` | a DFX profile (`profile`: a bundled name, a file or inline; `overlays`; `process`) whose limits on wall thickness and air gaps are reported for the promoted candidate (see [Walls and air gaps](#walls-and-air-gaps)) |

Quantity sources: `{"target": ID}` (a declared target), `{"rays": {"target": ID}}` (the share of a spot target's
pupil rays that reach its plane), `{"paraxial": {"components", "wavelength_nm", "quantity"}}` (EFL, BFL, ... of the
engine's paraxial analysis), `{"solids": {"quantity", "component", "member"}}` (the thinnest glass gap of the
optical-solid check) and `{"mtf": {...}}` (an MTF floor; a constraint only). The
[evaluation adapter](evaluation-adapter.md#quantity-sources) describes each.

The edit op `set_optical_model_value {model_id, path, value}` reaches one number of a declared model by JSON pointer,
for example `/surfaces/1/radius_mm`, `/surfaces/0/conic` or `/surfaces/0/aspheric_coefficients/0`; a decimal string
stays a string. It works in `os-optics-kit edit` and in variable templates, and an omitted `nominal` is read from it.

The whole spec is checked before any evaluation. An unknown key, a malformed source, MTF as an objective, `trf`
with an aggregation other than `sum_squares`, a nominal outside its bounds, an op that cannot be applied at the
nominals (a misspelled `instance_id`, for example), an observation, component or member the Project does not have, an
imaging request the engine does not accept, or `trf` tolerances that are all below machine epsilon is refused with
`SPEC_INVALID` and the `path` of the offending field (exit 4), and nothing is written; a nominal whose fields disagree is
`NOMINAL_AMBIGUOUS`, a Project with configurations and no `configuration` is `CONFIGURATION_REQUIRED`,
a `configuration` the Project does not declare is `CONFIGURATION_UNKNOWN`. A command-line usage error is `BAD_ARGUMENT`.

## Method

- The solvers work in scaled variables `z = (x - start) / scale`, starting from the nominal values.
- `trf` is `scipy.optimize.least_squares(method="trf")` on the adapter's residual vector: the objective errors, then
  each constraint's violation `max(0, -margin)` as a quadratic penalty. It needs `aggregation: sum_squares`.
- `slsqp` is `scipy.optimize.minimize(method="SLSQP")` on the adapter's objective, with every constraint margin
  `>= 0` as an inequality constraint. It uses `ftol` only.
- Derivatives are central differences with the step `diff_step` in variable scales, one-sided at a bound, and taken
  between the two bounds when they are too close for one step on either side. Every probe is an engine evaluation: counted, cached by the exact candidate vector (a repeat costs nothing), written to
  the history, and never outside the bounds.
- `max_evaluations` is a hard cap on engine evaluations, the start and every probe included: the evaluation that
  would exceed it is not run.
- Feasibility is the adapter's: every constraint holds and, under `ray_loss: infeasible`, no objective or constraint
  read a target that lost pupil rays. The best candidate is the feasible evaluation with the smallest objective.
- The search is deterministic: the same spec and engine give the same evaluations in the same order, with any
  number of workers.

Lost rays. A spot RMS (`spot_rms_mm`) counts only the pupil rays that reach the plane, so a search can shrink a spot
by vignetting it. Under the default `ray_loss: infeasible` a candidate that loses pupil rays is not feasible. When
the start already loses rays, the command's output says so under `start`, with the readings and what to do: narrow the
beam to the aperture, or set `ray_loss: report` and bound the loss with `rays` constraints, as the aspheric example
below does. A `rays` value changes in steps of one ray: its finite-difference derivative is zero, or a spike
where a probe crosses a step, so neither solver can see the limit coming. Keep the variable bounds local around a
start that holds it. The best candidate is always taken from the feasible evaluations.

Active constraints. `trf` treats each constraint as a quadratic penalty, so where a constraint is active it
converges just outside it. Its last point is then not feasible: the termination reason is `CONVERGED_INFEASIBLE` and
the status `STOPPED`, with the best feasible evaluation as `best`. A last point within 1e-6 of every limit (in
constraint scales), as SLSQP lands on a binding nonlinear constraint, counts as on it. Use `slsqp`, or a smaller constraint `scale` (a
stiffer penalty), when a constraint is expected to bind.

Choosing the method. For spot RMS objectives, start with `slsqp`, above all when there are fewer spot targets than
variables. `trf` estimates the curvature from the residuals' first derivatives, so two spot targets show it two directions
of a 14-variable design; `slsqp` builds its estimate up from successive gradients. Use `trf` when `rays` limits bind:
`slsqp` steps through a limit whose derivative reads zero, and on the aspheric lens it stayed at the start. When a search
stalls, rerun with the other method from the same start; the history shows which one got further. Best feasible objective
(sum of squared spot RMS / 0.01 mm) after a number of evaluations, same start and limits for both, os-optics 0.19.0:

| Design | Variables / spots | Limits | Start | `trf` after 40, 120 | `slsqp` after 40, 120 |
| --- | --- | --- | --- | --- | --- |
| Cemented doublet, front radius 3 % off | 4 / 3 | none | 17.5 | 0.0030, 0.0008 | 0.0008, 0.0008 (converged at 109) |
| Sonnar telephoto lens, two radii off | 5 / 2 | `rays` | 0.347 | 0.0233, 0.0135 | 0.0154, 0.0124 |
| The same lens, all radii free, five off | 14 / 2 | `rays`, EFL | 1.27 | 0.120, 0.0184 | 0.0245, 0.0110 |
| Aspheric lens of [Verification](#verification) | 5 / 9 | `rays` bind, EFL, thickness | 162 | 97.1, 94.1 | 161.9, 161.9 |
| Cemented doublet, front radius and image plane only | 2 / 3 | none | 17.5 | 0.00076, 0.00076 (converged at 64) | 0.00084 (converged at 26) |

After 400 evaluations the 14-variable search reached 0.0115 with `trf` and 0.00045 with `slsqp`. `x_scale: "jac"` gave
`trf` no consistent gain on the first four.

## Parallel probes

Finite-difference probes are most of a search's evaluations: a central-difference Jacobian of n variables is 2n
probes. `--workers N` (or `solver.workers`, or `optimize.run(..., workers=N)`) evaluates the probes of each
Jacobian concurrently on worker processes:

```bash
os-optics-kit cases copy aspheric-lens --dest .
os-optics-kit optimize aspheric-lens/studies/optimize-aspheric.json --out opt-aspheric --workers 10
```

- The pool has min(N, 2n) processes, started with the `spawn` method while the start is evaluated, each with one
  numerical-library thread. Each worker builds the problem and its own engine session once from `DIR/spec.json`
  and keeps them for the whole run; only candidate vectors go to a worker and only the evaluated result comes
  back. Probe i of a Jacobian always runs on worker i mod (pool size). The start and the solver's steps, and the
  verification, stay in the calling process.
- **The results do not depend on N.** The probes are recorded in probe order with the indices a serial run gives
  them, and repeats, cache hits and the budget are settled as without workers: a budget that runs out in the
  middle of a Jacobian stops at the same evaluation. `history.jsonl` and `result.json` are the same for every N
  except each evaluation's `seconds` and the timing counts. N is how the search runs, not what it computes, so it
  is not written to `spec.json` or `settings`.
- `counts.workers` is N, `counts.parallel_seconds` the wall time spent on probe batches, and `counts.pool` (null
  with one worker) the pool: `workers` (its size), `start_seconds` (from spawning until every worker was seen
  ready), `batches` (probes and seconds of each Jacobian's batch; the first includes the start-up),
  `workers_detail` (each worker's `startup_s` engine import, `ready_s`, `init_s` problem and session build and
  `first_evaluation_s`), `fallbacks` and `respawns`.
- N above the logical CPUs is refused (`BUDGET_INVALID`). From Python, `session_factory` (which also makes the
  workers' sessions) and the `edit` and `paraxial` functions must be module-level functions or classes the
  workers can import (`BAD_ARGUMENT` otherwise), and a script must guard its entry point with
  `if __name__ == "__main__":`.
- A worker that dies (killed, out of memory) loses no probe: the calling process evaluates it, with the same
  result, and the worker is started again for the next Jacobian (`fallbacks`, `respawns`). A worker whose
  `spec.json` gives another problem than the calling process's stops the run (`PROBE_POOL_MISMATCH`, exit 4).
  Ctrl-C stops the workers and ends the run `INTERRUPTED` (exit 130) with the probes that had finished recorded;
  no worker process is left.
- Workers pay when a probe costs about a second or more. Starting a worker (spawn and engine import) takes about
  1.5 to 2.5 s on a lightly loaded machine and overlaps the start evaluation. The beam expander's probes take about
  10 ms, so it gains nothing; the aspheric lens's take about 1.3 s on os-optics 0.15.0.

Measured on the aspheric lens (`studies/optimize-aspheric.json`, five variables, ten probes per Jacobian;
os-optics 0.15.0, Linux, 16 logical CPUs shared with other jobs, so the load is given with each row). A warm
Jacobian is one after the workers' first probes.

| Measurement | 1 worker | 10 workers | Ratio | 1-minute load |
| --- | --- | --- | --- | --- |
| Second Jacobian of `--max-evaluations 23`, two runs each | 13.4 s, 16.4 s | 5.15 s, 3.90 s | 2.6×, 4.2× | 21 to 34 |
| Warm Jacobian on fresh probe points, four repeats | 65 to 109 s | 11.5 to 16.0 s | 5.1× to 7.1× | 52 to 79 |
| Pool start-up (spawn until every worker is ready) | | 3.8 s; 13.9 and 14.5 s | | 23; 21 to 70 |

The workers' results were equal to the calling process's in every repeat. On a loaded machine a probe takes longer
in a worker than alone (4 to 15 s against 1.3 s), so the ratio depends on what else runs.

## Expensive constraint sources

Every probe of a Jacobian evaluates every source. When one source costs much more than the others, for example the
optical-solid check or an MTF floor, two spec options reduce that cost.

**First lever: forward differences.** `solver.difference: "forward"` takes one probe per variable instead of two, so
a Jacobian costs n probes instead of 2n, for every source. The price is accuracy: the derivative error grows from
O(h²) to O(h) in the step h (`diff_step`). A quantity with a curved response gets a less accurate slope, so the
solver may need more iterations or stop a little short of the optimum.

**Lagged rows** (opt-in) evaluate the expensive sources at fewer Jacobians:

```json
"solver": {"method": "trf", "lagged": {"sources": ["solids"], "refresh_every": 3}}
```

- At a lagged Jacobian the probes leave out the sources of the listed kinds (`target`, `mtf`, `paraxial`, `solids`,
  `rays`), and those Jacobian rows are copied from the last full Jacobian. The other rows are computed from the
  probes as usual.
- The first Jacobian is full, and then every `refresh_every`-th one. With 3, Jacobians 0, 3, 6, ... are full and a
  reused row is at most two Jacobians old. `refresh_every` is required; with 1 every Jacobian is full and the search
  is the one without `lagged`.
- The start, every step and the solver's last point are evaluated in full. A lagged probe never stands in for a full
  evaluation: a step that lands on a lagged probe's candidate evaluates it again.
- `best`, `closest`, `feasible_count` and `infeasible_reasons` come from full evaluations only, and the verification
  evaluates the best Project again in full, as without the option.
- When the solver converges on a lagged Jacobian, the search continues from that point with a full Jacobian, and
  from the second such restart on with full Jacobians only. `CONVERGED` therefore always rests on fresh derivatives;
  `counts.lagged.confirmations` counts the restarts. The Jacobian a stop rests on is the one its test used: for
  `slsqp` and a `trf` `gtol` stop the Jacobian at the last point, for a `trf` `ftol`/`xtol` stop after an accepted
  step the Jacobian that gave that step. The restarts share `max_iterations` in its own unit (`trf` function
  evaluations, `slsqp` iterations).
- With `--workers` the workers evaluate lagged probes the same way. The calling process decides the refreshes, so the
  history does not depend on the worker count.
- A lagged probe's history line adds `"lagged": ["solids"]`. For those sources its value, margin, `satisfied` and
  residual are null, and its `feasible` is null (false when a computed constraint fails). `result.json` adds
  `counts.lagged` (`sources`, `refresh_every`, `jacobians` begun, `full_jacobians`, `lagged_jacobians`,
  `lagged_rows`, `lagged_evaluations`, `confirmations`) and `termination.last_jacobian_lagged`. Without the option
  neither key appears and the outputs are unchanged.
- The spec is refused with `SPEC_INVALID` (`path` `solver.lagged...`) when a listed kind is read by no objective or
  constraint, when under `slsqp` an objective reads a listed kind (SLSQP's objective gradient is one row over every
  objective, so only constraint sources can lag), and when under `trf` every residual row would lag.

The trade-off: a lagged row is a derivative taken at an earlier point. Where the quantity's slope changes quickly, the
solver steps on a stale slope. It may need more iterations, or run out of budget where a full search converges; an
MTF floor or a thickness limit that becomes active between refreshes is the typical case. A probe that only a lagged
source would make invalid is scored on its other sources.

**Why skipping a source at the probes is not offered.** A skipped source would leave its Jacobian rows at zero.
SLSQP would then linearize that constraint as flat and step through it, and `trf` would see no gradient of its
penalty. This is the failure described for `rays` limits under [Method](#method). A lag keeps a real gradient, only
an older one.

Measured on the aspheric lens (`studies/optimize-aspheric.json` with `"lagged": {"sources": ["solids"], ...}`,
`trf`, one worker; Linux, 16 logical CPUs heavily shared with other jobs, 1-minute load 54 to 105, so each process
got about a quarter of a CPU). The arms of each row ran at the same time, so they saw the same load; CPU is the
process's user and system time, which the load disturbs less than the wall time.

| Run | Lagged evaluations | Wall time change | CPU time change |
| --- | --- | --- | --- |
| One probe, full against `skip: solids`, 30 interleaved pairs (os-optics 0.15.0) | | −14 % (median) | −18 % (median), −23 % (mean) |
| `--max-evaluations 23`, `refresh_every` 3, three runs (os-optics 0.15.0) | 10 of 23 | −9.9 %, +1.0 %, −3.8 % | −7.7 %, −6.2 %, −5.2 % |
| `--max-evaluations 23`, `refresh_every` 3, two runs (engine main) | 10 of 23 | −1.7 %, −9.1 % | −7.9 %, −8.3 % |
| The spec's 150 evaluations, `refresh_every` 3, two runs (os-optics 0.15.0) | 80 of 150 | −12.0 %, −10.2 % | −9.6 %, −8.5 % |
| The spec's 150 evaluations, `refresh_every` 8, two runs (os-optics 0.15.0) | 109 of 150 | −13.8 %, −12.0 % | −13.3 %, −11.5 % |

Lagging the solid check saves about a fifth of a probe here, and only the lagged probes save it, so a whole run saves
about 5 to 14 %; it does not reach a quarter. The computed numbers of a lagged probe equal the full
probe's, hashes included. Every lagged run's best was a full evaluation, `REPRODUCED` and feasible with denser
sampling; at 150 evaluations its objective was 94.14 against 94.09 without the lag.

## Read the result

| Status | Exit | Meaning |
| --- | --- | --- |
| `CONVERGED` | 0 | the solver met its tolerance at a feasible point (`termination.solver_index`) |
| `NO_FEASIBLE` | 1 | no candidate was feasible: no `best-project.json`; `closest` and every margin in `history.jsonl` |
| `STOPPED` | 2 | budget, iteration cap, a solver stop, or convergence at an infeasible point, with a feasible best |
| `INTERRUPTED` | 130 | Ctrl-C; the files written so far are kept |

A finished optimization of a Project that belongs to a requirement is recorded in the design tree as one node,
which holds the best Project with `result.json`: the command's output names it under `node`
([finished runs become nodes](design-tree.md#finished-runs-become-nodes)).

`--out` holds `spec.json` (the spec as run, defaults filled in and the base Project inlined: it runs again by
itself), `history.jsonl` (one line per engine evaluation: `index`, `role` (`start`, `step`, `jacobian`),
`candidate`, objective, values, margins, `infeasible`, `rays_lost`, `reason`, `seconds`, identity hashes, and
`lagged` on a [lagged probe](#expensive-constraint-sources)),
`result.json` and `best-project.json`. `result.json` (schema `os-optics-kit.optimize` v1):

- `termination`: `reason` (`CONVERGED`, `CONVERGED_INFEASIBLE`, `BUDGET_EXHAUSTED`, `ITERATION_LIMIT`,
  `SOLVER_STOPPED`, `INTERRUPTED`), the solver's message and status, its last point (`solver_x`) and that point's
  evaluation index (`solver_index`), and with `solver.lagged` whether the Jacobian the solver's stop rests on was
  lagged (`last_jacobian_lagged`);
- `counts`: `evaluations` (by role), `cache_hits`, `iterations` (null when the budget stopped the solver before it
  returned), `seconds`, `verification_evaluations`, `workers`, `parallel_seconds`, `pool`
  ([Parallel probes](#parallel-probes)), and `lagged` with `solver.lagged`;
- `variables`: each nominal and where it was read (`given`, `base`, `default`);
- `best` and `start`: candidate, objective, each objective and constraint with value, margin, `active` and its
  `conditions` (target, plane, source, wavelength, quantity, binding gap), `active_constraints`, `worst_residual`,
  `ray_loss`, identity; `closest` replaces `best` when nothing is feasible;
- `feasible_count`, `infeasible_reasons` (`CONSTRAINT_VIOLATED`, `RAYS_LOST`, an invalid candidate's reason code;
  full evaluations only with `solver.lagged`);
- `verification`: `reproduction` evaluates `best-project.json` as written in a fresh session and compares every
  value, margin and residual (`REPRODUCED` or `MISMATCH`); `dense` evaluates it again with the `verify` ops and
  imaging and lists each value before and after and whether feasibility changed;
- `identity`: engine version and build, catalog, base Project hash, `start_reproduces_base`, spec digests.

### Walls and air gaps

A centre and an edge of sound thickness can enclose a point where the two surfaces almost meet, and two lenses can
close up at their rims while the vertices stay apart. `best.geometry` measures both on the best Project: the smallest
thickness of every glass element and the smallest gap between neighbouring lenses and mirrors, tilted, decentred and
folded layouts included ([how it is measured](dfx.md#walls-and-air-gaps)). With `robust`, every directly reviewed candidate has the same record in `robust.reviews[]`. It
runs on promoted candidates only, not at each search step, and it **reports**: the ranking, the status, the exit code
and `best-project.json` are the same whatever it finds. To make a thickness steer the search, use a `solids`
constraint or a [policy](constraint-policy.md) rule.

- `status`, the worst of the findings:

| Status | Meaning |
| --- | --- |
| `GEOMETRY_ERROR` | surfaces cross, two bodies share volume, or a profile is not defined: the part cannot exist |
| `UNRESOLVED` | not decided: a surface shape the search does not describe, a gap too close to contact to tell, a limit that is not decided, or `error` when the check could not run |
| `LIMIT_NOT_MET` | sound geometry that misses a limit of the given profile; `limits` holds the rule, the limit and its policy |
| `WARNING` | the Engine warns (`KNIFE_EDGE`), or two bodies touch |
| `OK` | none of these; without a profile it says nothing about manufacture |

- `findings`: every subject that is not `OK`, with `element_ids`, `surface_ids`, `minimum_mm` at `location` (radius
  from the axis; `VERTEX`, `INTERIOR` or `RIM`) and, for a gap, its two `points_mm`, `bound_mm` (the certified lower bound; `tight` when the two agree), and
  `reasons`;
- `minimum_wall` and `minimum_air_gap`: the limiting element and pair, also when nothing is wrong (also on stdout);
- `cemented`: glass in contact by design, which is no gap; `without_body`: thin lenses; `not_measured`: other optics
  that take part in no gap, such as prisms and stops.

No limit applies unless the spec names a profile. Rules on `min_thickness_mm`, `edge_thickness_mm` and
`min_air_gap_mm` apply. The bundled `public-screening` limits only the edge: set the others in your own profile.

## Optimize against manufacturing errors

Omit `robust` or set `"robust": {"enabled": false}` for the nominal workflow. For a short run from the copied
`interop-optimization` directory, add a uniform axial error of ±0.1 mm in L2's frame. The three samples illustrate
the calculation and provide no useful production yield estimate.

```python
import json
from pathlib import Path
from os_optics_kit import optimize

path = Path("studies/optimize-expander.json")
spec = json.loads(path.read_text(encoding="utf-8"))
spec["robust"] = {
    "metric": "mean_loss", "weight": 1.0, "shortlist": 2, "audit": 1,
    "tolerance": {
        "cohort": "development", "seed": 7, "samples": 3,
        "parameters": [{
            "name": "axial", "unit": "mm",
            "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
                     "frame": {"component": "L2"}, "translation_mm": [0, 0, "$value"]}],
            "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}
        }]
    }
}
result = optimize.run(spec, "opt-robust", spec_dir=path.parent, max_evaluations=8)
print(result["robust"]["decision"], result["robust"]["locked_project_sha256"])
```

The optimizer requires `value_use: exact` and a positive `robust.weight`. The tolerance study draws one
`development` table from the specified seed and parameter distributions or `physical_groups`. Each probe, step
and recheck uses the same offsets around its own nominal. A zero offset must preserve that candidate. Omit
`nominal` on a `set_*` parameter that tracks a variable. A change of physical error basis disqualifies the
candidate. Keep nominal sources, targets and environment fixed. Model source error in the tolerance
parameters when appropriate. Only `verify` may change the compute budget.

The score is the nominal objective plus `weight × metric`. TRF receives the square root of that extra term as
one residual before the constraint penalties. Nominal feasibility still applies. Choose one metric.

| Metric | Development value |
| --- | --- |
| `mean_loss`, `worst_loss` | Mean or maximum sum of squared sample residuals, including scaled constraint violations |
| `failure_rate` | Fraction of samples that violate the optimizer's feasibility rules |
| `optical_failure_rate`, `joint_failure_rate` | Fraction failing the tolerance study's optical or joint test after locked-focus compensation. Supply `tolerance.compensation.conditions` and a unit acceptance policy for the joint test |

For [locked focus](locked-focus.md), supply one relative compensator in mm. The joint metric inherits
the [unit acceptance policy](constraint-policy.md) from the optimizer, or accepts it as
`robust.tolerance.compensation.constraint_policy`. If both are supplied they must agree.
Diagnostic readings stay in the report and cannot trigger a fallback.

Failure rates have flat regions where a finite-difference step sees no change. An unresolved sample prevents
selection. Under `ray_loss: infeasible`, clipped readings cannot supply comparable losses. Assembly profiles tied
to a single Project belong in a separate tolerance run after selection. The solver budget counts candidates.
Each complete evaluation adds the specified sample count and any focus trials. Lagged probes still evaluate
the development term in full.

The history records search scores. Before selection, the optimizer repeats the start, the best `shortlist`
feasible alternatives (default 1) and up to `audit` discarded points (default 1, 0 disables the audit). It
audits the nearest infeasible points first. Fresh sessions apply the same `verify` changes to each point.
Only `set_compute_budget` and `imaging.launch_grid` can change. The best feasible direct result must reproduce
in another session. A mismatch leaves the next verified candidate eligible, including the start.

In this mode `start`, `best`, `closest` and feasibility counts refer to direct checks. `best-project.json` uses
the direct compute budget. `result.json` records the imaging request, sample identities, both scores, feasibility
changes and failures under `robust`. The locked Project digest is `robust.locked_project_sha256`. Freeze both
designs with [paired tolerance comparison](paired-tolerance.md), declaring every development seed, before
running independent tolerance studies. Optimization never reads a holdout. Use a development study for
[group interventions](sensitivity-interventions.md).

## Verification

Beam expander (catalog-free, os-optics 0.14.0). The independent ABCD optimum of the case script is
200.0572873 mm.

| Spec | Method | Status | Evaluations | Separation (mm) | From ABCD |
| --- | --- | --- | --- | --- | --- |
| `optimize-expander.json` | `trf` | `CONVERGED` | 42 | 200.0572870 | 3e-7 mm |
| `optimize-expander.json` | `slsqp` | `CONVERGED` | 9 | 200.0572869 | 3e-7 mm |
| `optimize-expander-infeasible.json` | `trf` | `NO_FEASIBLE` | 42 | closest: 200.0572870 | closest margin −1.128 |

Aspheric lens ([aspheric-lens](../../cases/aspheric-lens), `studies/optimize-aspheric.json`): five variables (L1
front radius, L5 back radius, L5 front fourth-order term, L2 front conic, image-plane position) in local ranges, the
nine spot RMS targets as objectives (of the case's 1.6 mm beams, about f/15.6), the paraxial EFL held at 50 ± 0.25 mm,
glass at least 3 mm thick, and the vignetting bounded with `rays` constraints (every pupil ray on axis and at 12.5°,
at least 75 % at 25°). Same start, bounds, requirements and budget (150 evaluations) for both methods; os-optics
0.14.0, wall times on a shared machine.

| Method | Status | Evaluations (start / steps / probes) | Feasible | Objective (start 162.0) | 25° F spot (start 86.2 µm) | Wall time |
| --- | --- | --- | --- | --- | --- | --- |
| `trf` | `STOPPED` (budget) | 150 (1 / 20 / 129) | 55 | 94.09 | 66.4 µm | 280 s |
| `slsqp` | `STOPPED` (budget) | 150 (1 / 29 / 120), 218 cache hits | 11 | 161.92 | 86.2 µm | 213 s |

The `trf` best keeps the EFL at 50.137 mm and every limit; with twice the pupil rings it stays feasible (objective
93.80, the 25° C share 0.750, at its floor). SLSQP linearizes the `rays` limits with a zero derivative, steps deep
into vignetting at once and cycles there: its best is a finite-difference probe beside the start. Without the `rays`
constraints `trf` reached an objective of 26.0, but only 44, 27 and 19 of the 96 pupil rays of the 25° field arrived:
the spots shrank by vignetting, which is what the constraints prevent.

## Reuse from Python

```python
from os_optics_kit import optimize

result = optimize.run("studies/optimize-expander.json", "opt", method="slsqp")
print(result["status"], result["best"]["candidate"], result["counts"]["evaluations"])
```

`optimize.run(spec, out_dir, *, session=None, session_factory=None, adapter_options=None, workers=None)` writes the
directory and returns `result.json`; `optimize.load_spec` validates a spec without evaluating it.
`os_optics_kit.study.solvers` holds the solvers: `solve(adapter, Settings(...), recorder, executor=None)` drives any
evaluation-adapter `Adapter` and returns every evaluation with the stopping reason; `best` and `closest` pick from
them. `os_optics_kit.study.probe_pool.ProbePool` is the executor of `--workers`.

Related: [Evaluation adapter](evaluation-adapter.md), [Studies](studies.md), `os-optics-kit sensitivity` to rank
variables and check an optimum.
