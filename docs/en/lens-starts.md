# Lens starting points and first-order recovery

[简体中文](../zh-CN/lens-starts.md)

Use `os-optics-kit architecture` for one lens starting point at a time. The command can build
a powered train or take a native Project, change its construction, restore first-order
quantities and run the resulting Project through the Engine. It leaves the source untouched.
Other Kit commands keep their existing behavior.

## Build a profile

Save this example as `start.json`. It cuts a thick singlet into two air-spaced pieces, then
varies the radius of the first face. A separate solution is optional.

```json
{"wavelength_nm":550,"waist_radius_mm":0.8,"image_distance_mm":48,
 "groups":[{"power_per_mm":0.02,"diameter_mm":12,"center_thickness_mm":4,
            "material":{"constant_index":1.5,"valid_band_nm":[400,700]}}],
 "mutations":[{"op":"split","model_id":"G1","new_id":"G1B","gap_mm":0.5,"fraction":0.5}],
 "recovery":{"max_evaluations":25,"efl_mm":{"goal":45,"tolerance":0.001},
             "radii":[{"model_id":"G1","surface_id":"S1","bounds_mm":[20,90]}]}}
```

```sh
os-optics-kit architecture start.json --out start --branch split
```

The first group starts at x = 0. A 1 mW Gaussian beam with its waist at x = −5 mm travels
along +X in air at zero pressure. `waist_radius_mm` is the 1/e² intensity radius. The
observation plane `image` has a 12.5 mm radius and lies `image_distance_mm` past the last
exit vertex. Each group after the first needs a positive `gap_mm` from the preceding exit
vertex to its entrance. Component and model IDs follow list order (G1, G2, …), including stops.

Each powered group supplies a nonzero signed design power in inverse mm and the remaining
native `lens.singlet` parameters including `diameter_mm` and `material`. For example, set
`shape_factor` to bend a fresh lens. A group with `opening_diameter_mm` is a native
`aperture.circular` stop. The Engine builds the radii and uses its own material and
environment conventions. Actual thick-system powers are measured again. This example
deliberately leaves bulk absorption unspecified. Geometric arrivals can have unknown power.

## Adapt a donor

To continue the previous example, save this file next to the `start` directory as
`continue.json`. The parent must contain that same Project. Use a new output directory
and a new solution name each time.

```json
{"project":"start/trial/project.json","components":["G1","G1B"],"source_id":"SRC",
 "wavelength_nm":550,"plane":"image",
 "mutations":[{"op":"bend","model_id":"G1","delta_curvature_per_mm":0.001}]}
```

```sh
os-optics-kit architecture continue.json --out next --parent split --branch bent
```

A donor is a Project object or a path relative to the spec. Give the component IDs in
propagation order and the source, wavelength (nm) and observation ID to probe. Name
`configuration` if the Project declares configurations. The trial uses that one state.
Use self-contained native models. An edited model must have exactly one placement on the
selected path, as its own component or as a direct member of a COMPOUND.

For a Lens donor, first inspect the original citation, locator, attribution, redistribution
terms, notices and any missing information. Supply the original file, the full
`os_optics_lens.reuse.inspect_donor` response in `lens` (inline or a JSON file) and a
nonempty `reuse_review` stating the basis for the intended use. Kit checks the LF-normalized
Project SHA-256, configuration and every reported medium against the original file. It checks
material fingerprints and catalog editions when supplied. The review must keep
`material_validation` at `NOT_PERFORMED`. Its `unconfirmed` list must identify any missing
publication locator, license association or media. A self-built design needs no locator.

Kit preserves the caller's report in `origin.lens`. The source citation and terms remain
caller-supplied (`origin.lens_source_verification` is `UNVERIFIED`). Check permission and
notice requirements for the intended use. See the [Lens donor workflow](https://github.com/JunLin615/os-optics-lens/blob/main/docs/DONOR_REVIEW.md).
Lens is optional. Ordinary Project input has no Lens dependency.

## Apply mutations in order

| Operation | Input and effect |
| --- | --- |
| `substitute` | Start with these edits. Give `model_id`, adjacent local `from_surface_id` and `to_surface_id`, and the new `material_id`. Use a declared material or add complete Project material records under `materials` with distinct IDs. |
| `split` | Give a singlet `model_id`, unused `new_id`, `gap_mm` between zero and the old center thickness, and `fraction` strictly between 0 and 1. The fraction goes to the first piece for both remaining thickness and thin power. |
| `bend` | Add `delta_curvature_per_mm` to both singlet curvatures, preserving their difference. A plane has zero curvature. |
| `spherize` | Remove a `fraction` in (0, 1] of the conic and even coefficients at `model_id`, `surface_id`. Continue from a saved child to do this in stages. |

Splitting keeps the original external vertices, faces and coatings. The two uncoated inner
faces have the same curvature, interpolated between the original curvatures, and the smaller
clear radius. Surface IDs are local to each model. The original rear face moves to the
new model. Check clearances and manufacturing feasibility separately.

A member of a compound unit that an operation moves past the unit's `DERIVED` envelope enlarges the envelope, as in
`edit`. An envelope with another status is a boundary: the operation is refused (`MEMBER_OUTSIDE_ENVELOPE`).

The optional `materials.json` holds only the proposed material changes, before flattening,
geometry and recovery. Pass its bytes to Lens `audit_material_substitution`. On refusal
use the recorded failure reason. If the Engine rejects a material while selecting a
configuration, `architecture.json` records `REFUSED` at stage `materials` with the original
review and Engine problems. Recovery and tracing do not run.
The material candidate can contain stale derived values
and can fail validation. Use `trial/project.json` for the tested state. Retain `origin.json`
for the previous definitions and editions. No glass is selected by resemblance.

## Read the result

The recovery step builds an [optimize](studies.md) problem with only EFL and/or BFL
objectives (mm). BFL is measured from the exit vertex of the last listed component.
Each goal has a positive absolute tolerance in mm, also used as its residual scale.
Each `radii` row names a model and local surface with a finite radius and supplies
increasing signed `bounds_mm` on one side of zero. The declared `max_evaluations` caps
the solver search, probes included. Fresh-session reproduction and the final full run
are separate. Use the same budget, source, wavelength, goals and trace conditions for a
control branch. Keep the actual counts alongside any comparison.

`architecture.json` records the origin, first-order states, engine identities, trial
checks, trace and exit reason. Inspect `edits.json` for geometry changes and
`recovery/` for the optimization spec, history, counts and termination. The real trace
is in `trial/run/`. With `--branch`, Kit archives the trial and evidence in the design
tree and writes `commit.json`. It uses `--parent` if supplied. Otherwise a changed
Project starts from a node for the original, and an unchanged Project is a root.
`--workspace` selects the tree. A refused edit leaves its input and reason on disk.

- Exit 0 means TRACED or RECOVERED. Both require a complete in-scope run with a pupil
  ray reaching the stated plane along the full direct path at the selected source and
  wavelength. RECOVERED also requires reproduced results and all requested first-order
  tolerances. A solver stop alone decides neither. Inspect lost rays, spot size,
  power and the original target assessments separately. A failed target stays failed.
- Exit 1 means no feasible optimizer candidate. Exit 2 means incomplete recovery or
  verification. Exit 3 means partial execution or outside model scope. Exit 4 means
  invalid or refused input. Ctrl-C exits 130.
- The structural signature records ordered model kinds, medium-interval counts and
  power signs at the requested wavelength. IDs, filenames and small same-sign bends
  do not change it. Different origins can share a signature. Count independent
  starts from the source and parent history, never from the number of output files.
