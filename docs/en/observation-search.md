# Compare and optimize observation measurements

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observation-search.md)

## Compare saved values

Choose a metric that represents the use case. Five discrete viewpoints can give a different choice from the center
alone. These illustrative rows lack instrument and sampling metadata, so the comparisons show `unverified` conditions.

```python
from os_optics_kit.observation.search import compare

rows = [
    {"id": "base", "role": "baseline", "report": {"W": [5, 3, 3, 4, 4]}},
    {"id": "wide", "report": {"W": [4, 4, 4, 4, 4]}},
    {"id": "gap", "report": {"W": [4, 5, None, 5, 5]}},
]
center = {"path": "W.0", "unit": "W", "goal": "max"}
weakest = {"path": "W.*", "reduce": "min", "count": 5, "unit": "W", "goal": "max"}
first = compare(rows, {"center": center})
second = compare(rows, {"weakest": weakest})
assert (first["best"], second["best"]) == ("base", "wide")
assert second["rows"][2]["comparison"] == "insufficient"
```

`compare(rows, metrics, conditions=...)` only reads the values supplied. The command `observe search` also accepts a
JSON object with `rows`, `metrics` and optional `conditions`. Each row needs a unique string `id` and a `report`.
One row may have `role` set to `baseline`. Reuse the `rows` from any search to try new rankings without tracing.

Each named metric reads a numeric `path` inside a report and declares a `unit`, such as `mm`, `W` or `1` for a ratio.
Use the same units as the report. A quantity with an explicit, conflicting unit is unavailable. Use an array of
literal keys for names containing periods. A list index starts at zero. For example,
`checks.spot.result.fields.*.target_r80_mm` with `reduce` set to `max` returns the largest target radius across fields.
Use `count` to require a specific number of contributions. A missing or nonfinite value anywhere in a reduction
makes the metric unavailable. The reductions are `min`, `max`, `mean`, `sum` and `rms`.

| Choice | Effect |
| --- | --- |
| Leave out `goal`, `min` and `max` | Report a column. Gaps in this column do not change the ranking. |
| `min` and/or `max` | Apply inclusive bounds. Without limits, `within_limits` is unknown. |
| `goal` | Choose `min`, `max` or a numeric target for absolute deviation. Without a goal, `best` is null. |
| `priority` | Rank lexicographically by increasing integer priority, then metric name. The default is 0. Ties keep input order. |
| `when` | Require exact values at the specified report paths, for example `{"checks.spot.coverage.truncated": false}` when this flag exists. |
| `allow_partial` | Explicitly include measurements whose selected check has partial applicability. See `limited` for such values. |

A usable check in a partial report can support a comparison independently. A missing objective or limit, a failed
check, a historical report, an out-of-scope quantity or different conditions prevent selection on that evidence.
Rows retain their reports, values, reasons, limit violations and differences from the baseline. Conditions default
to the reported `conditions` object. For a deliberate change of viewpoint, pass a subset like
`["frame", "sources", "sampling"]` to fix only those inputs. A missing required condition prevents selection.
Use `false` to disable the condition comparison. Review assumptions for inputs absent from the recorded conditions.

## Explore requests

Edit the generated JSON to choose the checks, reference frame, sampling and objective. The example compares
the power collected through selected paths and also reports the full received power and a spot measurement.
A reflection count alone cannot identify light in the intended image or viewing window.

```bash
python -m os_optics_kit observe example search --out sweep.json
python -m os_optics_kit observe search sweep.json --directory measurements --out results.json
python -m os_optics_kit observe search sweep.json --directory measurements --resume --out resumed.json
```

The Python interface takes the same plan. Reconstruct a candidate request independently of the optimizer.

```python
from os_optics_kit.observation import example
from os_optics_kit.observation.search import candidate_request, search

plan = example("search")
plan["budget"] = {"max_evaluations": 2, "max_traces": 2}
result = search(plan)
for row in result["rows"]:
    print(row["id"], row["state"], row["values"])
    if row["id"] == result["best"]:
        request_to_repeat = candidate_request(result["plan"], row)
```

Each entry in `variables` points into the existing `request` with `path`, or ties several fields using `paths`.
Values are in the fields' native units. The optional `unit` labels the results. Unmentioned fields stay fixed.
The original request is included as a baseline by default. Set `baseline` to `false` to omit that extra comparison.
A local solver still evaluates its initial point.

| `method` | Parameters |
| --- | --- |
| `grid` (default) | Cartesian product of explicit `values` (including discrete choices), numeric `offsets` from the initial fields, or a `count` of evenly spaced points within `bounds` (one gives the midpoint). Variables are ordered by name. |
| `paired` | Pair corresponding entries of equal-length lists instead of taking the Cartesian product. |
| `sensitivity` | Change one variable at a time. For numeric probes, `slope_per_unit` divides the change in the metric by the change from the baseline. |
| `tolerance` | Specify `draws` and optionally `seed` (default 0). A numeric `tolerance` gives a symmetric uniform half-width and `sigma` a Gaussian standard deviation. Each variable draws independently. All its bound fields share the offset. The summary counts evaluated limits, undecided draws and out-of-bounds proposals separately. |
| `local` | Specify continuous `bounds` per variable. The Kit's bounded SLSQP solver optimizes the first goal under the declared limits. Additional goals break ties in ranking. The variable `scale` defaults to the span. For each metric, `scale` sets its solver units. The scalar objective uses a monotonic inverse hyperbolic sine. |

Bounds are inclusive. Out-of-bounds proposals are recorded without clipping or tracing. A local search needs distinct
bounds, a shared starting value within them and a goal or a limit. The optional `solver` object accepts
`max_evaluations` (default 200 solver evaluations), `max_iterations`, `ftol`, `diff_step` and `difference`
(`central` or `forward`). For discontinuous aperture changes, compare explicit levels and check sensitivity to the
sampling. `best` always describes the measured feasible candidates. Solver termination is reported separately.

## Control the work

The optional plan `budget` limits new evaluator calls (`max_evaluations`), new traces (`max_traces`), independent
launches (`max_samples`), elapsed seconds (`time_limit_s`) and bytes of evidence and checkpoints
(`max_storage_bytes`, excluding temporary ownership metadata and your output JSON). A request can have its own
`budget`, including `max_memory_mib` per evaluation and `max_crossings` for stored history. Limits use the tighter
available allowance. The worker scheduler reserves shared quotas before dispatch and returns measured unused
allowances. Unknown costs retain their reservation. Tight limits can reduce simultaneous work.

Pass `--workers N` or `workers=N` to use the [study schedulers](studies.md). Python scripts that launch processes
need an `if __name__ == "__main__":` guard. Ctrl-C or a Python cancellation event passed as `cancel` stops new work.
Running evaluations stop at checkpoints. `stop_reason`, `planned`, `unlisted`, individual states and `cost` describe
what ran and what remains. The number of proposals in a local search is determined during optimization.
Exit code 0 means the search command returned a report. Check `execution` and `stop_reason` before using
the ranking. A budget stop or partial evaluation can leave planned candidates without measurements.

In a serial search the last compatible set of ray evidence stays in memory by default. This lets one trace serve
several observation windows. Set `memory_cache` to `false` to turn off implicit retention. To bound it in Python,
pass `cache_dir=ObservationCache(max_bytes=...)` from `os_optics_kit.observation`. A supplied cache directory
takes precedence. Use a directory to share evidence across worker processes. In `cost`, `evidence_hits` counts
new measurements from cached rays, `peak_cache_bytes` tracks the largest retained payload and `reused` counts
whole reports that needed no new measurement.

Here only the square region on a fixed receiver changes. The declared conditions include the frame, sources
and sampling. The requested power is a comparison column without a target or pass threshold.

```python
from os_optics_kit.observation import example
from os_optics_kit.observation.search import search

request = example("layers")
request["checks"] = [{"kind": "flux", "select": {"region_mm": [-4, -4, 4, 4]}}]
result = search({
    "request": request,
    "variables": {"window": {"path": "checks.0.select.region_mm",
                             "values": [[-2, -2, 2, 2], [-1, -1, 1, 1]], "unit": "mm"}},
    "conditions": ["frame", "sources", "sampling"],
    "metrics": {"power": {"path": "checks.flux.result.power_W", "unit": "W"}},
    "budget": {"max_traces": 1, "max_storage_bytes": 0},
})
print(result["cost"], [r["values"]["power"] for r in result["rows"]])
```

The optional `--directory` stores the plan and individual reports atomically. Use `--resume` with it to reuse
completed reports for matching requests and implementations. Incomplete measurements stay separate. An external
project file, run directory or other mutable dependency is read again. `--cache-dir` independently selects the
observation evidence cache. Neither option requests a complete Engine export. Changing only ranking criteria
requires no new measurements. For a fully offline comparison, pass saved rows to `compare`.
