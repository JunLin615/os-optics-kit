# lens-starting-point: study a reference layout

Use a record to learn a structure (groups, stop position, cemented and aspheric elements) without starting from
its numbers. The reference may differ from the record you retrieve as a starting point.

## Read the structure

```
os-optics-lens inspect ID                              # configurations, fact_keys, native_project
os-optics-lens inspect ID --prescription summary       # members in order, positions, surfaces per member, materials
os-optics-lens inspect ID --prescription full --max-output-bytes 262144   # radii, aspheric coefficients, media
os-optics-lens inspect ID --fields first_order.effective_focal_length_mm,first_order.total_track_mm
os-optics-lens inspect ID --provenance                 # source, publication, attribution, license
```

A member with three surfaces is a cemented doublet; a surface with `aspheric_coefficients` is aspheric; an
`APERTURE_STOP` member marks the stop. Members before the stop form the front group, those after it the rear
group. Facts the record does not state stay unknown; the Project's own planes are not record facts.

## Record template

Fill one per reference and keep it with the work (Markdown or JSON with the same rows):

| Row | Value |
|---|---|
| Record | id, revision, title, collection, lens snapshot id |
| Source | `provenance.source`, publication id and example, attribution, license |
| Native Project | `native_project.sha256`, engine version it was made with |
| Configurations | ids used (`null`: the Project as written) |
| Structure | front group, stop, rear group; cemented and aspheric members; materials |
| Facts used | fact, value, unit, basis, conditions |
| Informs the new design | which feature is reused and why |
| Brief | each constraint with its unit and kind (hard, target, preference) |
| Differences from the brief | value against limit, in the brief's unit |
| Unknowns | facts the record does not state, with how they will be checked |

Filled for the worked example (`workflows/lens-starting-point/example.md`):

```json
{"record": "patent-us20250258361a1-ex03", "revision": 2, "collection": "sigma-ff", "snapshot": "d641fe50020a2391",
 "source": "Sigma US20250258361A1, Numerical Example 3; native Project and record MIT",
 "native_project_sha256": "27b4733d42f8fbaf51b0bcaa0f5949ce4bca35f17e07f96d9a2cc57121609cc6",
 "configurations": [null],
 "structure": "L1-L5, STOP, L6-L12; cemented L5, L7, L11; aspheric L3, L6, L9, L12",
 "facts": {"efl_mm": 35.06, "entrance_pupil_f_number": 1.30, "vertex_to_sensor_mm": 17.72,
           "total_track_mm": 125.79},
 "informs": "stop after a five-element front group; rear group with three aspheres; 17.7 mm back focus",
 "brief": "35 mm (33-37), f/2 or faster, F-d-C sampled, image circle >= 43.27 mm",
 "differences": ["samples 587.72 nm only, not F-d-C", "title says f/1.24, the computed f-number is 1.30"],
 "unknowns": ["image circle: no record fact"]}
```

Never copy a reference's numbers into a design without its attribution and license terms. A structural idea
taken from a patent example cites the publication and example number.
