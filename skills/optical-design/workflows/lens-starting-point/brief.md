# lens-starting-point: from a brief to a query

1. Write the brief as rows: quantity, value, unit, kind (hard limit, target with tolerance, preference, or a check
   after retrieval), source (`user` or `assumed`; an assumed limit is a check after retrieval). Keep it as
   `brief.json` beside the work.
2. See what the collection holds: `os-optics-lens facets --facet design_type --facet image_format --facet band`.
3. Map every row to a fact: `os-optics-lens fields --fact KEY` gives the unit, operators, condition keys, the number
   of records that state it and an `example_constraint`. Values are in the fact's unit (`_mm`, `_nm`; f-number `1`).

## Choose the fact the brief means

| Brief item | Fact | Watch |
|---|---|---|
| Focal length | `first_order.effective_focal_length_mm` | per wavelength and configuration |
| f-number, infinite object | `aperture.entrance_pupil_f_number` | stop-dependent: needs a blocking stop |
| Band | `spectrum.sampling_wavelengths_nm`, `includes_all` + `tolerance` | `band` facet: discovery only |
| Back focus to the sensor | `first_order.final_powered_vertex_to_sensor_mm` | pin `conditions` `includes_cover_glass` |
| Paraxial back focal length | `first_order.back_focal_length_mm` | last vertex to paraxial focus, another endpoint |
| Image circle | `image_format.image_circle_diameter_mm` | few records state it |

A hard constraint that few records can answer leaves the rest `UNCONFIRMED` (`FACT_MISSING`) and ranks the few
that answer it first. Check it after retrieval instead and note it as unknown. `continuous_coverage_nm`
`covers_interval` matches only a `CONFIRMED` coverage (no record of the example's snapshot confirms 486-656 nm).

## Two searches

- `--mode specification`: hard `constraints` only; does a record meet the brief as stated?
- `--mode starting_point`: `targets` (`{fact, target, tolerance}`) rank near matches by normalized deviation;
  hard constraints still drop a `DOES_NOT_MATCH` record (keep the brief's hard range there too: a target alone lets
  a 28 mm record `MATCH`). `preferences` break ties; an unknown ranks last.

Quick flags (`--where 'FACT OP VALUE'`, `--target FACT=VALUE~TOL`, `--prefer FACT:desc`, `--filter FACET=V`)
suit short queries; a request file holds tolerances and conditions:

```json
{"mode": "starting_point",
 "filters": {"facets": {"design_type": ["camera_lens"], "image_format": ["full_frame"]}},
 "constraints": [{"id": "efl_hard", "fact": "first_order.effective_focal_length_mm", "op": "between_inclusive",
    "value": [33, 37]},
   {"id": "fno", "fact": "aperture.entrance_pupil_f_number", "op": "lte", "value": 2.0},
   {"id": "fdc", "fact": "spectrum.sampling_wavelengths_nm", "op": "includes_all",
    "value": [486.1, 587.6, 656.3], "tolerance": 0.5}],
 "targets": [{"id": "efl", "fact": "first_order.effective_focal_length_mm", "target": 35, "tolerance": 2}],
 "preferences": [{"fact": "first_order.final_powered_vertex_to_sensor_mm", "direction": "descending"}],
 "limit": 6}
```

`os-optics-lens search --request brief-start.json`. Read each candidate's `rank.explanation`, `shortfalls`
(target deviations, hard gaps) and `unknowns` (reason codes).

## Compare and choose

`os-optics-lens compare A B C --fields K1,K2` puts facts side by side. A `null` cell is listed in `missing`.
`comparable: false` with `differs_by` (conditions, units, sampling grid) means the numbers answer different
questions: do not rank on them. Record every departure from the brief (faster than needed, long track, a
missing fact) before you choose; then `workflows/lens-starting-point/start-design.md`.
