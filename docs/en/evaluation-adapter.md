# Evaluation adapter: parameters, objectives and constraints for your own solver

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/evaluation-adapter.md)

`os_optics_kit.study.evaluation_adapter` turns a Project into a function of named parameters for an optimiser,
a root finder or a scan you write yourself. Each call edits the Project, evaluates only what the declared quantities
need on one `os_optics.local.EvaluationSession` (os-optics 0.14.0), and returns a fixed-length residual vector with
every value, margin and reason behind it. For a batch of independent Projects in worker processes, use the study
executor instead ([Studies](studies.md#candidate-designs-and-external-search-code)). For a bounded local search
with a history and the best feasible Project, use `os-optics-kit optimize` ([Optimization](optimize.md)), which runs
on this adapter.

## Declare the problem

```python
import json
from pathlib import Path

from os_optics_kit.study.evaluation_adapter import Adapter, Constraint, Objective, Problem, Variable

REFOCUS = [{"op": "transform", "selector": {"ids": ["focus"]}, "frame": "design", "translation_mm": ["$value", 0, 0]}]
problem = Problem(
    project=json.loads(Path("project.json").read_text(encoding="utf-8")),
    variables=[Variable("refocus", REFOCUS, (-2.0, 2.0), unit="mm", scale=0.1)],
    objectives=[Objective("spot", {"target": "spot_radius"}, scale=0.02)],
    constraints=[Constraint("waist", {"target": "waist_location"}, minimum=-0.5, maximum=0.5, scale=0.5)])
adapter = Adapter(problem)
result = adapter.evaluate({"refocus": 0.3})   # or adapter.evaluate([0.3]), in declaration order
```

| Part | Fields |
| --- | --- |
| `Variable` | `name`, `ops` (edit ops of `os-optics-kit edit`; `"$value"` is the value in `unit`), `bounds` (finite, low < high), `nominal`, `scale` |
| `Objective` | `name`, `source`, `goal`, `scale` (> 0), `weight` (>= 0) |
| `Constraint` | `name`, `source`, `minimum` and/or `maximum` (finite, `minimum <= maximum`), `scale` (> 0) |
| `Problem` | `project`, `variables`, `objectives`, `constraints`, `aggregation` (`sum_squares`, `sum_abs`, `max_abs`), `imaging`, `invalid_residual`, `value_use` (`exact`, `reported`), `ray_loss` (`infeasible`, `report`) |

Objective and constraint names are unique together: they name the residuals (`problem.residual_names`). A
declaration that breaks these rules raises `ProblemError` when the `Problem` is built.

## Quantity sources

- `{"target": TARGET_ID}`: a target the Project declares, evaluated through the Engine's `requirements`.
- `{"paraxial": {"components": [ID, ...], "wavelength_nm": W, "quantity": Q}}`: the Engine's paraxial analysis
  (`os_optics.local.paraxial_analysis`) of the candidate's components at `W`; `Q` is `efl_mm`, `bfl_mm`, `ffd_mm`,
  `front_principal_plane_mm` or `rear_principal_plane_mm` (optional `axis` `X` / `Y` and `source_id` as in the
  analysis). Conic and polynomial terms do not change paraxial power. A value the analysis states as null (the
  `efl_mm` of an afocal pair) is `NO_VALUE`; an analysis it refuses is `ANALYSIS_REFUSED` (stage `paraxial`). One
  analysis per request serves every quantity of a candidate. When the session has `paraxial_analysis`
  (`EvaluationSession.paraxial_analysis`), the analysis runs through it on the candidate the session has just
  evaluated and compiles none of its elements again; otherwise it runs through the function. The reply is the same.
- `{"solids": {"quantity": Q, "component": ID, "member": ID}}`: the optical-solid check (`solid_check`): the smallest
  `Q` (`min_thickness_mm`, `edge_thickness_mm`, `centre_thickness_mm`, `clear_aperture_min_thickness_mm`) over the
  glass gaps of the component (and COMPOUND member; every element when none is named). The reading names the binding
  gap under `binding` (instance, member, surfaces, medium).
- `{"mtf": {"observation": ID, "frequency_cyc_per_mm": F, "direction": "tangential"}}`: the MTF curves of the
  imaging analysis of plane `ID`, read at `F`. MTF is a constraint only: an MTF source, or a target whose metric
  name contains `mtf`, is refused as an objective.

To constrain a [polychromatic MTF](mtf.md), enable `"polychromatic": true` in `Problem.imaging`
and select the exact `quantity_id`, for example `SRC#poly.mtf_tangential`. For a sagittal
constraint also set `"direction": "sagittal"` and use `SRC#poly.mtf_sagittal`. Omit `wavelength_nm`
for a spectral sum. A source-only or unqualified constraint continues to test individual lines
even when a sum is requested. If that exact sum is missing, selection fails with `MTF_SOURCE_NOT_FOUND`.

The imaging analysis states one MTF curve per source and wavelength: `SRC#0`, `SRC#1`, `SRC#2` for one source at
three wavelengths, `SRC0_0#0` … `SRC2_2#0` for three field points at three wavelengths. An MTF constraint covers
every single-line curve of its direction unless it narrows them with `source_id`, `wavelength_nm` (matched within
0.05 nm) or `quantity_id`. It holds when it holds on every selected curve. Its result names the binding curve
(`quantity_id`, `source_id`, `field_id`, `wavelength_nm`, `value`, `margin`) and lists every curve under `members`. A
selection that matches no curve is the reason `MTF_SOURCE_NOT_FOUND`, which lists the curves the analysis states. When
the Engine declines a selected field before producing its curves, the constraint returns `QUANTITY_UNAVAILABLE`. Its
`members` include the Engine's `.field` record and reason, such as `PUPIL_UNDERSAMPLED`. Passing curves from other
fields cannot establish that constraint. An `EXACT` curve that violates it does decide it: the constraint is then
`satisfied: false` with the margin of the used curves, and a curve that is not used is listed under `members` with a
null `margin`.

The result and each entry in `members` copy the field from the corresponding Engine quantity scope.
For `field_reference: SOURCE_AXIS`, `field_angle_deg` is the unsigned angle from the beam named by
`field_reference_source_id`. For `DESIGN_Z`, the Engine gives the angle from the positive design Z axis
or, for a finite object, its radial distance from that axis in `object_height_mm`. The adapter omits
missing coordinates. Only an explicit zero means on axis. To use these fields, follow the
[source installation instructions](../engine-alignment.md#develop-against-an-engine-source)
with [Engine main](https://github.com/JunLin615/os-optics/tree/main).

`Problem.imaging` is the imaging request (`launch_grid`, `psf_half_width_um`, `psf_samples`, ...). Without it
the adapter uses `launch_grid` 24, which undersamples many pupils: the curves then read `OUT_OF_MODEL_SCOPE`.
Pass the case's own request, for example `cases/achromatic-imaging/imaging-request.json`. When every MTF constraint
of a plane names its `source_id` (32 at most), the request asks for those fields only, and when every one names
`wavelength_nm`, for the Engine's spectral lines within 0.05 nm of them only; a request that states `fields` or
`wavelengths_nm` itself is kept. The Engine analyses each line on its own, so the numbers are the same and fewer
lines are traced. Each MTF result records the request it was read from (`imaging_request`).

## Lost rays

`spot_rms_mm` and `spot_centroid_*` are computed from the pupil rays that reach the plane: a ray clipped on the way is
not part of the RMS, so vignetting can make a spot smaller. A reading of such a target carries
`pupil_rays_launched` and `pupil_rays_arrived` of the arrivals it selects (plane, `source_id`, `wavelength_nm`,
`path_id`, `crossing_index`), and the source `{"rays": {"target": ID}}` reads their ratio `arrived / launched` (unit 1)
for such a target, so a constraint can bound the vignetting. `Problem.ray_loss` decides what a loss means:
`"infeasible"` (default) makes the candidate `feasible: false` with `RAYS_LOST` in `infeasible`; `"report"` only
records it. The residuals are the same either way, and `ray_loss` lists each objective or constraint that read a loss.

## What a value is

Every reading has a `value_kind`, by the rule of the study tables: `EXACT`, `BOUNDED` (a lower or upper bound),
`QUANTITY_UNKNOWN` (an estimate, an `UNKNOWN` quantity or an MTF curve whose refinement check did not converge),
`OUTSIDE_MODEL` (status or state `OUT_OF_MODEL_SCOPE`, a model-scope finding that names the target, a failed
validity check), `UNDECIDED` (a target status other than PASS, WARNING or FAIL) or `NO_VALUE`. Target readings
also carry the Engine's `status` and `assessment`; MTF readings carry the curve's `state`, `convergence` and
`value_basis` or `basis_note`.

With `value_use="exact"` (the default) only `EXACT` values are used; any other reading makes the candidate invalid
with `QUANTITY_UNAVAILABLE`, except beside an exact curve that already violates its MTF constraint (above). With
`value_use="reported"` every finite value is used for the residuals and its kind is recorded; a constraint read from a
value that is not exact has `satisfied: null` unless an exact value violates it, and `feasible` is `null` when a
constraint is not established.

## The result

`CandidateResult` (`as_dict()` for JSON):

| Field | Meaning |
| --- | --- |
| `valid` | the candidate was evaluated and every quantity is used |
| `residuals` | always `len(objectives) + len(constraints)` entries: `sqrt(weight) * (value - goal) / scale` per objective, then `max(0, -margin)` per constraint |
| `objective` | the `aggregation` of the objective errors (constraint violations do not count) |
| `residual_objective` | `sum(r ** 2 for r in residuals)`; with `sum_squares` it equals `objective + sum(violation ** 2)` and `dls_compatible` is true |
| `feasible` | every constraint holds (`true`), one is violated or pupil rays were lost under `ray_loss: "infeasible"` (`false`), or not established (`null`) |
| `infeasible`, `ray_loss` | why a valid candidate is not feasible (`CONSTRAINT_VIOLATED`, `RAYS_LOST`); the readings that lost pupil rays |
| `objectives`, `constraints` | one entry per declared item with value, kind and facts; empty on an invalid candidate |
| `evaluation`, `identity` | the Engine's evaluation scope and the identity of the numbers |
| `reason` | for an invalid candidate: `code`, `stage`, `message` and details |

An invalid candidate keeps the residual length: each entry is `invalid_residual` (1000 by default; choose it above
any residual a valid candidate reaches), and for `OUT_OF_BOUNDS` it grows with the distance outside the bounds, up
to `sqrt(sys.float_info.max / (2 * len(residuals)))` so that the sum of the squared residuals stays within half the
float range (`violation` is `null` when the distance itself overflows). `residuals`, `objective` and
`residual_objective` are finite or `null` in every result, so `json.dumps(result.as_dict(), allow_nan=False)` accepts
them. `evaluate` never raises for a candidate. Reason codes:

| Code | When |
| --- | --- |
| `OUT_OF_BOUNDS` | a value outside its bounds or not a finite real number |
| `UNKNOWN_VARIABLE`, `MISSING_VARIABLE` | the candidate names a variable the problem does not declare, or omits one (a sequence: too many or too few values) |
| `EDIT_REFUSED` | the edit ops refused the value |
| `PROJECT_REFUSED`, `PLAN_REFUSED`, `RUN_STOPPED` | the Engine refused the Project or the evaluation plan, or stopped |
| `ANALYSIS_REFUSED` | the imaging or paraxial analysis refused the request (`stage` `imaging` or `paraxial`) |
| `MTF_SOURCE_NOT_FOUND` | an MTF selection matches no curve |
| `QUANTITY_UNAVAILABLE` | a quantity was not computed, or its value is not used under `value_use` |
| `RESIDUAL_NOT_FINITE` | a residual or margin overflowed (for residuals, `not_finite` names them and `residuals` holds `null` in their place) |
| `AGGREGATE_NOT_FINITE` | every residual is finite, but `objective` or `residual_objective` exceeds the float range (a residual near 1e154 or above squares past it); `overflowed` names which, `residuals` and `largest_residual` keep the finite values. Larger scales or smaller weights bring them into range |
| `ENGINE_ERROR` | any other Engine error |

Partial evaluation. `adapter.evaluate(x, skip={"solids"})` computes every source except those of the listed kinds
(`target`, `mtf`, `paraxial`, `solids`, `rays`): the session is asked only for what the other sources need, so the
skipped analyses do not run. The optimizer uses it for [lagged Jacobian rows](optimize.md#expensive-constraint-sources).
The result says what it left out: `lagged` lists the skipped kinds the problem reads (`as_dict()` has the key only
then); a skipped objective or constraint has `value` null and `lagged: true` (a constraint also `margin` and
`satisfied` null) and a null residual; `objective` is null when an objective was skipped, `residual_objective` is
null and `dls_compatible` false; `feasible` is false when a computed constraint is violated (or computed readings lost
pupil rays under `ray_loss: "infeasible"`), else null. The computed numbers and `engine_input_hash` are those of the
full evaluation; `result_hash` also covers the target readings, which are not computed when `target` is skipped, so it
then differs. Without `skip` the evaluation is the full one.

A session evaluates one candidate at a time: do not call one `Adapter`, or adapters that share a session, from
several threads. For parallel evaluation, create one `Adapter` per process.

## Example

[`cases/expansion-focus/adapter_example.py`](../../cases/expansion-focus/adapter_example.py) scans the refocus
offset of the expander/focus design, one candidate outside the bounds included, and prints every result as JSON:

```bash
python cases/expansion-focus/adapter_example.py
```
