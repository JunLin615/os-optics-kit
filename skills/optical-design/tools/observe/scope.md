# Control the evidence and cost

An observation request is a JSON object. Choose the input, checks and any recording and resource limits.
Paths inside a request file are relative to it. CLI destinations are relative to the current directory.

- `array` holds a build specification. `project` holds a native Project or its filename.
- `artifact` names saved evidence. `run` names a full run directory. Both are read without tracing. Include a
  Project with an artifact to detect changed input, and report historical measurements as such.
- Use `groups` for a native model, e.g. `{"u":["A/S1"],"v":["B/S1"]}` and `"axes":["u","v"]` in path options.
  Array requests include groups and frames. `frames.board` can carry center_mm, normal, u, v, size_mm and
  z_range_mm. A physical surface ID is distinct from a monitor ID.
- Give a top-level `plane` or choose one per check. A unique declared target can supply it. Whole-plane
  `power` includes beams. Request `"options":{"bounds":true}` on power only if untraced-power bounds matter.
  `flux` measures sampled rays only. Never add several monitor planes as total energy.

## Reuse

```json
{
  "artifact":"evidence.json", "mode":"read_only", "plane":"IMG",
  "checks":[
    {"kind":"flux","crossing":"first","select":{"region_mm":[-1,-1,1,1]}},
    {"kind":"views","options":{"half_sample":true}},
    {"kind":"spot","options":{"target_uv_mm":[0,0]}}
  ]
}
```

Crossing defaults to `all`. `first` and `last` follow the recorded same-plane lineage before any counting,
window or class filters. `counted:false` includes uncounted rows. Select on `source_ids`, `wavelength_nm`
[low,high], `region_mm` [umin,vmin,umax,vmax], `classes`, `orders`, `groups`, `surface_ids` or `sequence`.
A check's `view` restricts the rays before measurement. Optional `test` compares a numeric result, e.g.
`{"path":"power_W","min":0.00001}` on flux. A check's execution status and decision are independent.

`"select":{"counted":false}` keeps only uncounted rows. For a proven earlier visit use
`"via":{"plane":"entry","select":{"region_mm":[-1,-1,1,1]}}` on a sampled check. The nearest selected
ancestor can serve several branches. Each contributes destination power only. Both planes need history.
Unresolved ancestry cannot prove a bypass. Read `plan`'s `evidence_gaps` for known limitations of a saved file.

Inspect `evidence.recorded_limits` for available plane bounds and global power stopped outside the model.
Keep global loss separate from the power admitted by a specific view.

## Live requests

- Minimal mode expands only shared dependencies. `checks: []` requests nothing. `placement` needs no trace.
  `record` defaults to auto. Choose `none`, `summary` for aggregate records, `crossings` for histories or
  `events` to save detailed segments. For bounded examples use
  `"record":{"detail":"summary","representatives":4}` with the `records` check.
- Optional `budget` accepts max_samples (launch positions), max_traces, max_crossings (history rows),
  time_limit_s, max_memory_mib and max_storage_bytes for evidence. Limits use Engine checkpoints and boundaries
  between measurements. `reference_cost` can contain a comparable report's cost for a rough time estimate.
  Derived emission can consume a separate excitation trace. Probe and scatter work can add time.
- `--cache-dir` reuses compatible self-contained runs. Different masks, geometry or sampling can need a new trace.
  For external jobs see `tools/jobs.md`. Use `--resume` with a search directory to keep completed candidates.
