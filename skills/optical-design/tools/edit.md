---
name: edit
description: List a Project's objects with editable values, units and frames, then apply edit operations by object ID with explicit units, checked by the engine and written atomically to a new file (optionally run). Use it to change a design reproducibly.
version: 0.4.0
command: os-optics-kit edit
requires: os-optics>=0.19,<0.20
kind: tool
---

# edit

## When to use

- Find object IDs, current values, units, frames and supported operations: `--describe [--ids A,B]`.
  `optical_model.values` is keyed by the `path` of `set_optical_model_value`; `--ids` takes a member's model id too.
- Move, rotate or re-parameterize components, sources, observation planes or targets by ID.
- Retry safely: a repeated identical edit reports `ALREADY_APPLIED` and writes nothing.

## When not to use

- Many values of one parameter: use `sweep`.
- Reading results only: use `summary`.

## Inputs

- `BASE.json`: a Project (never modified).
- `--edits EDITS.json`: a list of operations (or `{"ops": [...]}`): `set_component_pose`,
  `set_source_model`, `set_observation_pose`, `set_target`, `set_component_product`, add/remove ops, `set_value` (any
  other field: `address` such as `environment/pressure_pa`),
  `transform` (`selector`, `translation_mm`, `rotation`, `frame` `"design"` or `{"component": ID}`,
  `pivot`), and `set_optical_model_value` (`model_id`, `path`: a JSON pointer into the model such as
  `/surfaces/0/radius_mm` or `/surfaces/0/aspheric_coefficients/0`, `value`; a decimal string stays one).
  `transform_member` (`model_id` of a compound unit, `member_id`, `translation_mm`, `rotation`) moves or tilts one
  member in its own axes, about its own origin. Numbers are in the field's unit (name suffix `_mm`, `_nm`, `_w`, `_deg`) or
  `{"value": x, "unit": "um"}`; unknown or incompatible units are refused.
- `--out NEW.json`; optional `--run RUN_DIR`, `--changes FILE`, `--overwrite`, `--expect-base-hash H`.

## Outputs

`NEW.json` (normalized, engine-checked, its modulator pattern files copied beside it) and `NEW.changes.json` (operations as given and normalized,
before/after values, base and output hashes). Each changed value is one field, inside lists too:
`path` `model.surfaces[S2].radius_mm` (list elements by `*_id`, else by index), `pointer`
`/model/surfaces/1/radius_mm` (the index, as `set_optical_model_value` takes it), `before`, `after`; a
list element added, removed or moved is one field with `change`. Stdout: one JSON document; status `EDITED`,
`ALREADY_APPLIED` or `DESCRIBED`, with `--run` the run's outcome.
A Project with configurations runs each: `run.configurations`, the least favourable outcome deciding.
Exit 0 edited / described; with `--run` 1 FAIL, 2 UNKNOWN, 3 out of model scope; 4 refused edit or
invalid input (JSON error on stderr with the operation index and code).
For `live run`, keep `--case` on `NEW.json`: its record names the parent version.

## Minimal example

`edits.json`:

```
[{"op": "transform", "selector": {"ids": ["L1"]}, "frame": {"component": "L1"},
  "translation_mm": [0, 0, {"value": 500, "unit": "um"}]}]
```

```
os-optics project example --kind focus > project.json
os-optics-kit edit project.json --describe --ids L1
os-optics-kit edit project.json --edits edits.json --out moved.json --run run-moved
```

The moved lens misses `focus_position`: FAIL, exit 1.

## Limits

- Every operation applies to the unchanged base; an edit the engine refuses writes nothing.
- Workspace frames (`{"group": ID}`) need a workspace; Project files have none (`FRAME_INVALID`).
- A compound unit's `DERIVED` envelope grows with a moved member; a stated one refuses it (`MEMBER_OUTSIDE_ENVELOPE`).
- `--describe` bands are advisory; the engine run decides validity.

## Version

0.4.0: change-record fields open lists (`pointer`, list segments in `path`, `change`; `schema_version` 2).
