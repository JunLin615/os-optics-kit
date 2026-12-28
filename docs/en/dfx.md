# DFX screening

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/dfx.md)

`os-optics-kit dfx` screens a Project for manufacture (DFM), assembly (DFA) and test (DFT). It compares measured
facts of the design (a lens element's thicknesses, a surface's slope and aspheric departure, the optical bodies'
overlaps, an assembly plan's findings, the form test methods that reach a surface) with the limit rows of a
capability profile, and writes one row per rule and subject with the measured value, the limit that applied, its
policy and its sources.

Checks are opt-in and never modify their inputs. The bundled profile
holds published typical capabilities and stated assumptions, so a report is a screening against stated limits, not
a supplier's approval. Prices, quotes, lead times, supplier commitments and actual process yield are out of scope.

## Install and entry points

`python -m pip install os-optics-kit` installs the command. `dfx check`, `dfx geometry` and `dfx pose` need the Engine `os-optics` (installed with
the kit); `dfx --help`, `dfx metrics`, `dfx rules ...` and `dfx profile ...` do not import it.

```text
os-optics-kit dfx check SOURCE [--family dfm,dfa,dft|all] [--rule ID] [--skip ID] [--lens ID]
                            [--plan PLAN_DIR] [--requirements REQ.json] [--spec SPEC.json]
                            [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
                            [--out DIR] [--overwrite] [--fail-on none|warning|unknown|fail]
os-optics-kit dfx geometry PROJECT [--configuration ID] [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
os-optics-kit dfx pose PROJECT.json --identity | --assembly A.json --focus-mm F [--profile NAME|FILE|DIR]
os-optics-kit dfx rules list [--family F] | rules show RULE_ID | rules validate PACK.json|DIR
os-optics-kit dfx profile validate NAME|FILE|DIR [--base NAME|FILE]
os-optics-kit dfx profile show [--format json|md] [--out FILE]
os-optics-kit dfx profile tolerance SPEC.json --mapping MAPPING.json --out STUDY.json
os-optics-kit dfx profile export --out DIR | profile import DIR --out PROFILE.json
os-optics-kit dfx metrics
```

```bash
os-optics-kit dfx --help
os-optics-kit dfx metrics
os-optics-kit dfx rules list --family dft
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

`metrics` lists every metric with its unit, definition, conventions and the context attributes a limit can be
scoped by; `rules list` every rule with its metric, comparator, number of limit rows and policies; `rules show` one
rule with its metric definition, limit rows and sources.

## Check a design

`SOURCE` is one of:

- a Project JSON;
- a saved run directory: alone, the checker checks the run's Project; with `--project P.json` it checks `P.json` and
  records the run's freshness against it (`inputs.run.freshness`). A run is the only source of the
  [angles of incidence](#angles-of-incidence-on-coatings);
- an assembly plan directory (`os-optics assembly plan`): the Project of its head revision, or `--plan-revision N`;
  the DFA family then uses that plan.

| Option | Meaning |
| --- | --- |
| `--family dfm,dfa,dft\|all` | the families to check, alone or combined (default all); repeatable or comma-separated |
| `--rule ID`, `--skip ID` | check only these rules, or leave these out |
| `--lens ID` | only these glass elements (`L1`, `UNIT/L4`, `D1:G2`); default every lens of the Project |
| `--plan PLAN_DIR` | an assembly plan of this Project for DFA (`--plan-revision N`, default the head) |
| `--requirements REQ.json` | tolerances per part and surface ([Requirements](#requirements)) |
| `--spec SPEC.json` | the lens spec of `cad export`: its numeric tolerances, chamfers and `3/` [form indications](#iso-10110-form-indications) are used, its other ISO 10110 code texts are [stated in fixed units](#other-texts-of-the-lens-spec) |
| `--profile NAME\|FILE\|DIR` | the base profile: `public-screening` (default), a profile JSON or a table directory |
| `--overlay FILE\|DIR` | an overlay layered on the base; repeatable, later ones win (`--rules PACK.json` is the same) |
| `--process ID` | one declared process forced on every measurement (default: by surface shape) |
| `--out DIR` | the report directory (default `./dfx`), new or empty; `--overwrite` replaces an earlier report |
| `--fail-on none\|warning\|unknown\|fail` | exit 1 when the worst selected status reaches this level (default `none`; `error` is `fail`) |

`--configuration ID` selects one configuration of a Project that has several; `--catalog FILE` names the public
optical catalog for catalog parts (default the local catalog store); `--select family:F|rule:ID` is another way to
select.

```bash
os-optics project run docs/examples/dfx/project.json --out-dir run
os-optics-kit dfx check run --project docs/examples/dfx/project.json --family dfm --out dfx-run
os-optics-kit dfx check docs/examples/dfx/project.json --family dfm --out dfx-gate --fail-on warning \
  --skip FAB.INFLECTION.MAX --skip FAB.AOI.MAX --skip FAB.AOI.RANGE --skip FAB.CA.MOUNT.MIN
```

A bare Project holds neither traced rays nor a mount, so the rules that need them are `NOT_EVALUATED`, which
`--fail-on warning` and `unknown` count. Give the data (a saved run, the mount openings) or skip the rules, as above.

## Read the report

`dfx.json`, `dfx.md` and `dfx.csv` are written in `--out` whatever the outcome. Stdout is a compact JSON summary
(`worst_status`, `counts`, `families`, `profile`, `gate`).
Each row of `dfx.csv` ends with a `notice` column. It carries the profile statement and any public-screening
notices so that a row copied into a spreadsheet still identifies the limits of the screening.
A lens with a diffractive structure is measured as its base surface: a notice names the surface, and no row checks its
zones, steps or relief depth.

- `summary.status`: the worst status of the selected families; `summary.by_family`: each family's status and counts.
- `rows[]`: `rule_id`, `family`, `subject.id` (`L1`, `L1/S2`, `L1/S2@CLEAR`, `L1+L2`, `plan:r0002/mnt-1`),
  `metric` (`value`, `state`, `unit`, `location`, `lower`/`upper` of an interval), `limit` (`limit_id`, `value`,
  `comparator`, `scope`, `policy`, `basis`, `source_refs`, `assumption`), `outcome`, `status`, `reason`, `message`,
  `details`.
- `coverage`: per rule its `state` (`EVALUATED`, `FAMILY_NOT_SELECTED`, `NOT_SELECTED`, `SKIPPED`,
  `DISABLED_BY_PROFILE`, `NO_MEASUREMENTS`) and `disabled_subjects`; `metrics_without_rules`.
- `spec_texts`: the [other texts of the lens spec](#other-texts-of-the-lens-spec) and what they state.
- `profile` (its layers with their hashes and the effective digest), `inputs` (sources with SHA-256), `sources`,
  `notices`.

| Outcome | Status | When |
| --- | --- | --- |
| `PASS` | `PASS` | the measurement meets the limit |
| `ADVISORY` | `WARNING` | it does not, under an `ADVISORY` policy |
| `MANUAL_REVIEW` | `UNKNOWN` | it does not, under a `MANUAL` policy: a person decides |
| `FAIL` | `FAIL` | it does not, under a `HARD` policy |
| `NOT_EVALUATED` | `UNKNOWN` (`OUT_OF_MODEL_SCOPE` for geometry outside the model) | no decision; `reason` says why: no data (`NO_SAVED_RUN`, `NO_MOUNT_STATED`, `NO_QUALIFIED_UNCERTAINTY`, `UNCERTAINTY_NOT_APPLICABLE`, `UNCERTAINTY_APPLICABILITY_UNKNOWN`, `UNCERTAINTY_UNBOUND`, `NO_ASSEMBLY_PLAN`, `UNINTERPRETED_DECLARATION`), no limit in scope (`NO_LIMIT_IN_SCOPE`, `SCOPE_ATTRIBUTE_UNKNOWN`), outside the model, an unresolved boundary (`BOUNDARY_UNRESOLVED`) |
| `NOT_APPLICABLE` | `NOT_APPLICABLE` | the rule does not concern the subject (an asphere rule on a sphere, no requirement stated) |

Nothing missing is ever reported as `PASS`. An interval value passes only when every value in it meets the limit.
A subject whose limit row is `DISABLED` gives no row; the rule's coverage lists it. A family that is not selected
appears in coverage only, and the rows of the selected families do not depend on it.

Exit codes: 0 whenever a report is written; 1 only through `--fail-on`; 4 a refused request (an unknown family,
rule or process, an invalid profile or requirements file, `OUTPUT_EXISTS`), with `{"error": {...}}` on stderr and
nothing written.

## What is measured

### DFM: lens elements and surfaces

Per glass element: centre thickness, edge thickness (at the outline), edge thickness of the oversize blank (the
outline radius + 0.5 mm, a blank 1 mm larger before final edging), minimum thickness anywhere, and outline
diameter over centre thickness. Per surface: clear-aperture margin and clear over physical diameter. Per surface and
domain, `CLEAR` (the clear aperture) and `MACHINED` (to the surface's own edge, else the outline): largest slope
angle, smallest concave local radius, vertex radius over domain diameter, largest aspheric departure and departure
slope, number of inflections. A stated [polishing overrun](#chamfers-and-polishing-overrun) adds the domain `OVERRUN`.
Requested tolerances from `--requirements` or `--spec` are screened against typical
capabilities: centre thickness, outline, radius, form PV and slope error.

- Surfaces: `PLANE`, `SPHERE`, `CONIC`, `EVEN_ASPHERE`. Derivatives are analytic. At the endpoint of a conic,
  a dimensionless radicand within eight floating-point steps of zero (measured at 1) counts as zero for
  either sign. A flat annulus holds that endpoint height.
- Departure is measured from the `VERTEX_AND_RIM` reference sphere: the sphere through the vertex and the profile
  point at the domain's rim (no tilt); it is zero at both. Planes and spheres have none (`NOT_APPLICABLE`). A
  surface deeper than its domain radius has no such sphere: departure is `UNRESOLVED`
  (`REFERENCE_BEYOND_HEMISPHERE`).
- A surface's form is `CONVEX`, `CONCAVE`, `PLANO` or `MIXED` (local curvatures of both signs, e.g. a gullwing).
- A local curvature is signed convex-positive: positive when its centre of curvature lies inside the glass. The
  concave radius is taken where the surface is concave seen from the air side, tangential or sagittal.
- Surface facts are certified, not just sampled. Each largest or smallest value (slope, local radius, departure,
  departure slope, sag range) starts from 257 samples refined by golden-section search. A branch-and-bound search
  then bounds it with outward-rounded interval arithmetic on the analytic profile and its derivatives. The value is
  `EXACT` when the certified bound meets the attained value to rounding level, at most 1e-6 of the value. Otherwise
  the row is `BOUNDED` between a certified value at the attained point and the certified bound (`NOT_TIGHT`), and a
  limit inside that interval is not decided. Rounding noise can leave a surface `BOUNDED` this way where its profile
  runs almost vertical, as an exact hemisphere's does at its rim. A narrow feature between two samples can therefore not pass unseen.
- Inflections are certified sign changes of the tangential curvature: each listed radius holds exactly one. If a
  stretch of the profile cannot be decided, the count is `BOUNDED` [proven, upper] (`INFLECTION_UNDECIDED`), and a
  limit of 0 passes only when the upper bound is 0. A form whose curvature sign cannot be decided leaves
  `surface_form` out of the context and the concave radius `UNRESOLVED` (`CURVATURE_SIGN_UNDECIDED`).
- Edge and minimum thickness are certified the same way. A sampled search seeds a branch-and-bound search over
  interval enclosures of both profiles: along the radius for a rotationally symmetric part, split at the own-edge
  radii; in x and y over the outline for a part with a cylindrical surface. Edge thickness is the minimum along the
  outline (a round, rotationally symmetric part: the thickness at the outline radius). A minimum held over a flat
  stretch along the radius is reported where the stretch starts. The row is `EXACT`, or `BOUNDED` between the
  certified lower bound and the attained value (`NOT_TIGHT`).
- `UNRESOLVED` (row `NOT_EVALUATED`) remains for a value that is not finite (a vertical tangent) or not defined.
- Out of model scope: cylindrical, toroidal, Zernike, XY and biconic surfaces, axicon terms and thin lenses
  (`OUT_OF_MODEL_SCOPE`). A Project states no chamfer, so `check` measures the glass before chamfering unless the
  requirements or the spec state one ([below](#chamfers-and-polishing-overrun)). For explicit rims use `pose`.

#### Angles of incidence on coatings

With a saved run as the source (`dfx check RUN`), two metrics per air-to-glass surface come from the rays the run
recorded in `ray_data.json`: the chief ray and the pupil rays of every path, over all sources and wavelengths. Nothing is
traced again. The normal is that of the surface the Project states, at the recorded point.

At each surface the check skips a chief ray marked `chief.physical[k] = false` at that step. For example, where a
branch carries light past the rim of a small lens, its pupil rays count and its reference axis is excluded. Older
records without the flag count every chief as before. To distinguish them, rerun the Project with the
[Engine source](https://github.com/JunLin615/os-optics) using the [source setup](../engine-alignment.md#develop-against-an-engine-source).

- `coating_incidence_deg`: the largest angle in air between a ray and the normal. Light that comes through the glass
  counts with the angle it leaves at, so both faces of a lens read alike.
- `coating_range_excess_deg`: how far the angles leave the range `valid_aoi_deg` of the surface's own coating record.
  The Engine compares only the chief ray with that range. A record with one design angle states no range
  (`COATING_STATES_ONE_ANGLE`).

`public-screening` asks for at most 30° on anti-reflection coated and uncoated surfaces (`FAB.AOI.MAX`, the ±30° for
which one supplier specifies its broadband coatings) and for no excess over the coating's own range (`FAB.AOI.RANGE`).
Both are `ADVISORY`. Mirrors, beam splitters, filters and polarisers have no public limit of this kind: their row is
`DISABLED`.

The value holds for the recorded rays. The outermost pupil rays of a Gaussian beam lie near 1.2 beam radii, not at the edge
of the clear aperture, and nothing is extrapolated beyond them. Every row with a value says so in its message, in
`details.covers` and in `dfx.md`: "It holds for the 97 recorded rays, out to r = 5.88705 mm of the 7 mm clear radius
(84 %)". For a rectangular clear aperture the clear radius is its half diagonal, and the text says so. `details` also
gives `largest_ray_height_mm`, `clear_radius_mm` and `covered_fraction_of_clear_radius`. To
screen a filled clear aperture, run a source that fills it. The row is `NOT_EVALUATED` without a run (`NO_SAVED_RUN`), for a run of another version of the
Project (`RUN_NOT_CURRENT`) and where no ray crosses the surface (`NO_RAY_AT_SURFACE`).

Where some rays are missing, the value is `BOUNDED` from below: it can break a limit, never meet it. That is so when the
run recorded its chief rays only, not every source, or only some rays of an extended emitter, and where the Engine did not
follow a ray to the surface (`RAYS_NOT_FOLLOWED`). It stops following a pupil ray that next meets another surface than its
chief ray, for example another lenslet of an array, or a large lens behind a small one it misses.

#### Clear aperture against the mount

`mount_aperture_margin_mm` is half the difference between the free diameter the mount leaves in front of a surface and
the surface's clear-aperture diameter, with both concentric. It is negative where the mount covers part of the clear
aperture, which `FAB.CA.MOUNT.MIN` reports as `ADVISORY`. A Project does not hold its mounts, so the opening comes from
the requirements file ([`mount_opening_diameter_mm`](#requirements): the bore of the seat, spacer or retaining ring),
else from the clear aperture that an assembly plan's mount states for the catalog lens it holds. Without either the row
is `NOT_EVALUATED` `NO_MOUNT_STATED`. It checks the light path only: seat width, contact stress and decentring are not
in it.

### DFA: optical bodies and assembly plans

From the Engine's optical-solid check of the Project: overlapping optical bodies, contact on the light path (no air
gap where light crosses), members outside a compound unit's envelope and other bodies inside it. Within a surface sequence,
`DFA.OVERLAP` also lists the two faces of each reported `AIR` or `VACUUM` gap (for example `A/S2+A/S3`).
It counts the Engine's `SURFACES_INTERSECT` errors on that gap and records the gap in `details.engine_gap`.
Glass thicknesses remain separate DFM measurements.

`min_air_gap_mm` is the smallest air gap between two neighbouring lenses, cemented groups or mirrors, inside a
sequence, a compound unit or between components, for example `L1/S2+L2/S1`. `public-screening` has no rule on it: add
one in your own profile. [Walls and air gaps](#walls-and-air-gaps) says how it is measured.

From the findings
recorded in an assembly plan revision: counts per category (collisions, beam clearance, interface mismatch,
support, board placement, adjustment, unmounted optics, missing mechanical data, unverified oblique clearance, other)
and `plan_error_finding_count`, every finding of Engine severity `ERROR` of any code. In `public-screening`,
overlap, light-path contact and plan errors (`DFA.PLAN_ERRORS`) are `HARD`; the category rules are `ADVISORY` or
`MANUAL`. A check the plan did not evaluate widens a count to an interval, so a limit of 0 is never met silently.
Without a plan the plan rows are `NOT_EVALUATED` `NO_ASSEMBLY_PLAN`; a plan of another Project is
`PLAN_PROJECT_MISMATCH`.

`plan_insertion_blocked_count` takes the plan's own assembly order. For each post holder, post and mount it counts the
parts set earlier, its own carrier excepted, that stand in the space it passes when lowered straight down to its
place. A final layout can be free of collisions and still fail this, for example where a wide mount set first reaches
over the place of a later holder. Bodies are the boxes the Engine checks layouts with, and the envelope the plan reserves
for a customer part, a light source, a declared envelope or an anchored optic (the box around it; the column kept free
below it is not a body). A part without either, such as a customer part with no envelope, leaves the count open. A count
says that a box is in the way, which a tilted path or another order may avoid, and `DFA.PLAN_INSERTION` asks for a
review (`MANUAL`). Not modelled, and listed in every row's `details.not_modelled`: sideways, tilted or threaded insertion
(the plan states a place, not a path), the lenses inside a barrel or a compound unit (the plan places the unit as one
part), how an optic enters its mount and how a customer mounts its own part (`details.own_insertion_not_modelled`
names those items).

`plan_access_region_blocked_count` counts the bodies inside the room a tool, an adjustment or a hand needs. No Project,
plan or mechanical document states that room, so you declare it in the requirements file
([`access_regions`](#access-regions)). Each region is one row, `plan:r0002/access:ID`: needed `AT_PLACEMENT`, the parts
set before the region's item count; needed `ASSEMBLED`, every placed part counts. The column a customer envelope keeps
free below it down to the board (`reserve_column`, which the Engine's layout check reserves: under the world-aligned box
around the turned envelope, wider than a yawed or tilted envelope's own footprint, up to the bottom of the part's
counted body) is where the customer's own support stands, whose shape no input states. For a horizontal cylinder
rolled about its own axis the Engine also reserves the corners of its world-aligned box beside the round body; the Kit
counts the round body alone there, the space the part takes, so a region in those corners is not blocked by it. A
region reaching into the column leaves the count open
(`CUSTOMER_SUPPORT_NOT_KNOWN`), so it never passes. `DFA.PLAN_ACCESS.ZERO` asks for a review (`MANUAL`) when the count
is above 0. Every row lists in `details.not_modelled` that an optic is taken as inside its mount's box and that how a
customer mounts its own part is not modelled. Without a declared region the rule's row has `access_purpose` `NONE`, which
the `DISABLED` gap row `DFA.PLAN_ACCESS.NO_REGIONS` covers: it appears in the coverage only.

### DFT: surface form test

For every surface over its form test domain, each test method of the profile is checked against its envelope
(shapes, forms, test diameter, R-number |R| / D, slope, departure, departure slope, inflections, sag depth: the
largest minus the smallest sag over the domain): `FEASIBLE`, `INFEASIBLE` or
`UNDETERMINED`. Two counts state geometric feasibility, not accuracy: standard areal methods
(`form_test_methods_standard_count`) and areal methods including dedicated tooling such as a CGH null
(`form_test_methods_any_count`); an undetermined method makes the count an interval. The ratio `T / (2U)`
(`form_test_uncertainty_ratio`) compares the required form PV tolerance T with a method's qualified expanded
uncertainty U (basis `USER_QUALIFIED`, `CALIBRATION_REPORT` or `SUPPLIER_STATED`); a published accuracy, noise or
repeatability figure is never used as U.

- **One setup at a time.** A method can list `configurations`, the real setups it stands for (for example one
  transmission sphere each). Each configuration's envelope keys replace the method's, except `requires`, which is
  merged (the union of both). The method is `FEASIBLE` only when one configuration passes every predicate at once,
  `INFEASIBLE` when every configuration fails, and `UNDETERMINED` otherwise. The row's details list every
  configuration's verdict. If several are feasible, they name the slowest cone that covers the test domain (the
  largest `min_r_number`).
- **Transmission spheres.** In `public-screening`, each standard 4 inch sphere covers an R-number band: from its
  cone (`min_r_number`) to 6 times its cone (`max_r_number`), where a mainframe with a 6X optical zoom (Zygo's
  setups guide) still gives a full-size interferogram; the cited Verifire HD has fixed 1X optics. A convex surface
  also needs `|R|` within the sphere's working distance. The test diameter is bounded by the cone at the part's
  radius, not by the beam. An R-number above every stock band (19.95) and up to 50 (Zygo's converger/diverger range)
  is `UNDETERMINED`; from 11 to 19.95 the F/2.4 and F/3.3 bands still apply. Above 50 a custom sphere is needed, so
  the method is `INFEASIBLE`. Sphere-based stitching
  of a curved part is `UNDETERMINED` until a supplier states its spheres; plano parts are not affected.
- **Departure reference.** The checker measures departure from the `VERTEX_AND_RIM` sphere. An envelope with a
  departure limit states the sphere its source used (`departure_reference`):
  - `VERTEX_AND_RIM`: the same as the checker's, compared exactly;
  - `MINIMAX_SPHERE`: the sphere (piston included) with the smallest largest deviation. The checker's value is an
    upper bound of it: at or below the limit is `PASS`, above it is `UNKNOWN`; the departure slope is `UNKNOWN`;
  - `UNSTATED`: both departure predicates are `UNKNOWN`.

  Planes and spheres have no departure under any convention.
- **Where U applies.** A qualified U states where it applies: `applies_to` (scope predicates in the limit-row
  grammar over the form-test context: `surface_shape`, `surface_form`, `material`, `element_shape`,
  `outline_diameter_mm`, `clear_diameter_mm`, `test_diameter_mm`, `characteristic`, `domain`) and/or `subjects`
  (element ids such as `A1`, or surfaces such as `A1/S1`). A U that states neither is never used for a number: the
  row is `NOT_EVALUATED` `UNCERTAINTY_UNBOUND`. `conditions` is a note and is never evaluated. Only a U whose predicates all hold, and
  whose `subjects` (when given) name the surface, gives a number. If a predicate fails or the subject is not listed,
  the row is `NOT_EVALUATED` `UNCERTAINTY_NOT_APPLICABLE`. If the context lacks an attribute, the row is
  `NOT_EVALUATED` `UNCERTAINTY_APPLICABILITY_UNKNOWN`, or an interval when another method's U applies.
  An `applies_to` that no surface can fail (such as `test_diameter_mm` `(0,)` alone) with no `subjects` is used as
  stated, for every surface the method can measure. The report's `notices` and the `warnings` of `dfx profile
  validate` then name the method, so that a U qualified on one part is not taken for a general one by oversight.

A bounded surface fact decides a predicate only when its certified bound does. An inflection count fails once one
inflection is proven and passes only when none is possible.

## Walls and air gaps

```bash
os-optics-kit dfx geometry docs/examples/dfx/project.json
```

`dfx geometry` answers one question: where is the glass thinnest, and where do two optics come closest? It takes a
Project or a saved run, needs no profile and writes no file. `geometry` on stdout holds the same record that `optimize`
adds to its [best candidate](optimize.md#walls-and-air-gaps): `minimum_wall`, `minimum_air_gap`, and in `findings` every
wall or gap that is not sound. With `--profile` or `--overlay` it also applies the limits on `min_thickness_mm`,
`edge_thickness_mm` and `min_air_gap_mm`.

The neighbours of a lens or mirror are the nearest ones its faces look at, on either side, and the nearest one beside
it when that is closer still, such as a lens in the other arm of a folded path or one whose rim comes close around a
smaller lens between them. Two ways of measuring, stated as `measured`:

- `ALONG_AXIS`: faces on one axis, over the outline both share, with the certified search of the glass thickness. A
  negative value means the faces cross.
- `SHORTEST_DISTANCE`: every other placement (tilted, decentred, beside each other, turned cylinders). It is the
  distance in space between the whole bodies, faces, flat rims and edges included, computed from the surfaces
  themselves and not from a mesh. `location.on` names the surface at each end, or `EDGE`. At a sloping rim it is shorter
  than the distance along the axis.

`minimum_mm` is the distance of the two `points_mm` (design frame), `bound_mm` a value no two points are closer than, and
`uncertainty_mm` their difference: at most 1e-6 mm, or 1e-7 of a gap above 10 mm. Two faces of nearly equal radii can use
up the search before that; `tight` is then `false` and the uncertainty larger.

| What is found | `status` and reason |
| --- | --- |
| two bodies share volume, or coaxial faces cross | `GEOMETRY_ERROR`, `BODIES_OVERLAP` or `SURFACES_CROSS` |
| the bodies touch | `WARNING`, `CONTACT` |
| too close to tell a gap from a contact | `UNRESOLVED`, `NOT_TIGHT` |
| a surface of a shape the search does not know, such as a Zernike sag or a mirror with a hole | `UNRESOLVED` with its code for a lens; a mirror is listed in `not_measured` |
| glass cemented within one element | listed in `cemented`: contact by design, no gap |

A mirror is measured with the substrate its Project states; without one only the reflecting surface counts, and
two such mirrors that cross are reported as `CONTACT`. Prisms, stops, plates without surfaces and mounts are not measured: `not_measured` lists those optics. `os-optics project check` tests
them for overlaps.

| Question | Command |
| --- | --- |
| Where is this design thinnest or closest? | `dfx geometry` |
| Is the candidate my optimization returns a possible solid? | `optimize`: `best.geometry` |
| Does it meet a shop's limits, with a report to file? | `dfx check` with a profile that has the rules |
| Do bodies overlap, prisms and mounts included? | `os-optics project check`, `os-optics assembly plan check` |
| Do named gaps, seats and a hood stay clear at one focus position? | `dfx pose` |
| Did an exported file keep the walls and gaps? | `export compare` |

## Check one focus command

`dfx pose` applies one signed displacement in mm along design +Z to a copy of the Project and asks the Engine to
check its solids again. Give the Project **before** that move. The command uses neither recorded assembly-plan
findings nor a focus search. The [example fixture](../examples/dfx/assembly.json) belongs to the
[example Project](../examples/dfx/project.json).

```sh
os-optics-kit dfx pose docs/examples/dfx/project.json --identity
os-optics-kit dfx pose docs/examples/dfx/project.json --assembly docs/examples/dfx/assembly.json --focus-mm -0.1 --profile public-screening
```

The example has a positive front adhesive margin of about 0.845 mm at the actual command. The stated adverse
allowance of 0.9 mm makes that margin negative in the separate full-limit calculation. Read both outcomes.

- `outcome` covers `checks` at this command. `TRAVEL` uses the closed `travel_mm` interval. A negative command is
  recorded by `negative_travel`. A nonpositive attained clearance or an Engine error gives FAIL. Unresolved
  clearance gives UNKNOWN unless another check fails. A completed report exits 0, a refused input exits 4.
- `full_limits` covers the named clearances over the closed travel interval, with the supplied worst-direction
  allowances deducted independently. Rigid axial motions put the worst signed gap at an endpoint. A translating
  seat sweeps the full axial band against neighbouring lenses. Two seat centres can cross within the stroke.
  This result has its own outcome. It does not count as a sample or certify unlisted hardware.
- `--profile` or `--overlay` adds `manufacture`, evaluating the existing minimum and edge thickness rules on the
  measured contours. Inspect its coverage for disabled scopes and metrics without rules. The profile's policy
  decides manufacturing limits separately from geometric interference.

### Fixture and shape inputs

Set `project_hash` to the Engine content hash from `--identity` when designing the fixture.
`ASSEMBLY_PROJECT_MISMATCH` requires reviewing the seat design against the changed prescription.
`moving` lists top-level component IDs that move together. Use a single configured Project.
All dimensions are in mm. Specify at least one of the following.

| Field | Geometry |
| --- | --- |
| `pairs` | Ordered IDs along design +Z, e.g. `[["A","B"],["B","cover"]]`. The second front minus the first back gives the signed axial gap over their shared radius. Optional `gap_allowance_mm` applies to each pair. |
| `seats` | Map a lens ID to a coaxial ring at zero command with `z_mm`, `width_mm`, `inner_radius_mm`, `outer_radius_mm` and a centred `bond_width_mm`. It follows the lens's command. `front_allowance_mm`, `back_allowance_mm` and `radial_allowance_mm` reduce the corresponding adhesive margins. The ring is also checked against the other named lenses and seats. |
| `hood` | `parts` lists enclosed lenses and their seats. The bore radius is `bore_radius_mm`. The lip's rear face is at `lip_z_mm + slope * (r - opening_radius_mm)`. The slope defaults to zero. Set `moving` to true for a hood travelling with the group. Optional `axial_allowance_mm` and `radial_allowance_mm` apply to lip and bore clearances. |
| `rims` | Map component IDs to surface IDs to Engine `RimSpec` arguments. Supply `outer_radius_mm` and optionally `shoulder_radius_mm`, `bevel_width_mm`, `bevel_slope` (positive magnitude). An enlargement requires both faces at the same radius. An Engine without explicit rim inspection gives UNKNOWN for these requests. |

Allowances are nonnegative one-sided stack values that the caller supplies. Omitted allowances are zero. Seat
and hood axes coincide with design Z. A side bond is checked for axial containment and radial room only.
The tool does not model adhesive flow, strength, or beam clipping.

Fixture dimensions, axial translations and allowances use the shortest round-trip decimal of each input number.
Common motion cancels before the clearance is rounded outwards for the report. A 0.2 mm bond centred at 3.9 mm
ends at 4 mm. It fails against a rear face at 4 mm at every common displacement. Likewise a seat with inner radius
10.3 mm around a lens of radius 10 mm leaves zero clearance after a 0.3 mm radial allowance. Only the full-limit
check fails in that example.

When the seat fits through the hood opening, `HOOD_TO_SEAT_OPENING` checks whether the radial allowance can
bring the seat under the lip. If so, the seat can still clear the lip axially throughout the stroke. Read
`radial_mm` and `axial_mm` in the full-limit row. The axial check includes the axial allowance and the highest
point on the lip reachable within the radial allowance. Contact in both directions fails.

### Geometry evidence

The named sections support round, rotationally symmetric two-surface singlets. For coaxial faces, the continuous
search splits at profile, tangent shoulder, platform and bevel boundaries. It reports the attained `value_mm`,
certified `lower_mm`, `r_mm`, face layers, `tight` and `exhausted`. The distance is axial. With tilt or
decentring, separating planes or closed radial intervals enclosing the entire glass can give a one-sided bound.
A nonpositive lower bound alone cannot prove interference. Unsupported shapes stay UNKNOWN.

For a coaxial gap, `points_mm` gives the two design-frame endpoints at the limiting radius. Across several
pairs, `minimum_air_gap.pair` names the least attained gap and `bound_pair` identifies the least lower bound.
If any pair lacks a bound, the aggregate lower bound stays unknown.

The original `ENGINE_SOLIDS` findings remain alongside any `ENGINE_RIMS` findings. In `dfx check`, a rejected glass
body retains the Engine finding and matching gap in the DFM details when available. A positive finite-body wall
can coexist with a rejected extrapolated profile. Neither result establishes an unobstructed optical path.

For a tolerance study, call `os_optics_kit.dfx.assembly.validate_assembly(assembly, nominal_project=base)` before the
draws and `check_pose(actual, assembly=assembly, focus_mm=command, nominal_project=base)` for each case. Pass the same
original Project as `base` and the corresponding perturbed Project before compensation as `actual`. The result includes
the nominal, input and posed Project hashes and the fixture digest. Count each sample using its actual outcome.

## Requirements

`--requirements REQ.json` (schema `os-optics-kit.dfx-requirements`, version 1):

```json
{
  "schema": "os-optics-kit.dfx-requirements",
  "schema_version": 1,
  "defaults": {"surfaces": {"*": {"form": {"pv": {"value": "0.5", "unit": "um"}, "definition": "IRREGULARITY"}}}},
  "parts": {
    "L1": {"centre_thickness_tolerance_mm": "0.05",
           "outline_tolerance_mm": {"plus": "0", "minus": "0.05"},
           "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}, "definition": "TOTAL",
                                        "test_domain": {"diameter_mm": "36"}},
                               "slope_error": {"value": "1", "unit": "um/mm", "window_mm": "1"},
                               "radius_tolerance": {"percent": "0.1"},
                               "polishing_overrun_mm": "1.5",
                               "mount_opening_diameter_mm": "37"},
                        "*": {"form": {"indication": "3/ 2(0.5); λ = 632.8 nm"},
                              "chamfer": {"width_mm": "0.3", "angle_deg": "45"}}}}
  }
}
```

- Numbers are JSON numbers or decimal texts, read exactly: 0 or a magnitude from 1e-12 to below 1e12 (`BAD_NUMBER`
  otherwise). Units are explicit: `nm`, `um`, `mm` for form PV and RMS, `um/mm` or `nm/mm` for slope error. A radius
  tolerance is `{"percent": x}` or `{"mm": x}`.
- `parts` are keyed by exact glass-element ids. An entry may state the `part_id` of the lens it was
  [written for](cad.md#the-lens-an-entry-was-written-for). If that id is another lens now, a notice in every output says so, names the
  next step, and the entry is used all the same. A part names a surface by its id (`S1`) or by face (`front`, `back`),
  which stays with its face when a cemented lens gains or loses a layer. A surface field comes from the part's surface
  entry, then the part's `"*"`, then the defaults' `"*"`; `null` states "no requirement" and hides the layers below.
- `form.definition` states what the PV covers: `IRREGULARITY` (power removed, like ISO 10110-5 irregularity) or
  `TOTAL` (the whole deviation from the nominal surface, power included). The published form grades are irregularity
  grades, so the bundled form rows compare only an `IRREGULARITY` request. A `TOTAL` request is `NOT_EVALUATED`
  `NO_LIMIT_IN_SCOPE`; a request without `definition` is `NOT_EVALUATED` `SCOPE_ATTRIBUTE_UNKNOWN`.
- `test_domain` is the clear aperture by default, or `{"diameter_mm": x}`. The bundled form grades hold over the clear
  aperture: a test domain larger than the surface's clear aperture finds no limit (`NOT_EVALUATED`).
- `slope_error` is the peak slope error over the evaluation window `window_mm` (for example 1 µm/mm over 1 mm).
  Slope errors over different windows are not comparable, so a limit applies only over the window it states (scope
  attribute `slope_window_mm`). The bundled limits hold over 1 mm: a request over another window, or with no
  `window_mm`, is `NOT_EVALUATED` (`NO_LIMIT_IN_SCOPE` or `SCOPE_ATTRIBUTE_UNKNOWN`), never `PASS`. A lens spec
  from `cad export` has no slope-error field; a `3/` text with a slope tolerance in it is not interpreted.
- `chamfer` and `polishing_overrun_mm` are described [below](#chamfers-and-polishing-overrun).
- `mount_opening_diameter_mm` is the free diameter the mount leaves in front of the surface
  ([Clear aperture against the mount](#clear-aperture-against-the-mount)). State it once for a barrel under `defaults`,
  `"surfaces": {"*": {"mount_opening_diameter_mm": "19"}}`.
- `form.indication` states the form as an [ISO 10110 `3/` indication](#iso-10110-form-indications), in place of `pv`,
  `rms` and `definition`.
- A `text` (fringes, waves) is carried as a declaration and never interpreted, also when it looks like a `3/`
  indication: a metric that needs a number reports `UNINTERPRETED_DECLARATION`.
- A field the requirements file states replaces the spec's value of the same field; every value records its source.
  An invalid file is refused `REQUIREMENTS_INVALID` with every problem listed.

### Access regions

`access_regions` declares the room a tool, an adjustment or a hand needs at a part of an assembly plan:

```json
"access_regions": [
  {"region_id": "M1-knobs", "holding": "L1", "purpose": "ADJUSTMENT", "needed": "ASSEMBLED",
   "box_mm": {"min": ["-35", "-20", "0"], "max": ["-12", "20", "40"]}, "note": "tip/tilt knobs at the back"},
  {"region_id": "H2-screw", "item": "hld-2", "purpose": "TOOL", "needed": "AT_PLACEMENT",
   "box_mm": {"min": [15, -6, 2], "max": [60, 6, 14]}}
]
```

| Field | Meaning |
| --- | --- |
| `region_id` | unique; a letter or digit, then letters, digits and `. _ -` |
| `item` or `holding` | exactly one: a plan item id (`hld-2`, `mnt-1`), or the design instance of an optic, for the item that carries it (its mount) |
| `box_mm` | the room as a box in that item's own frame, the frame its mechanical identity and its plan pose use; `min` below `max` on every axis |
| `purpose` | `TOOL` (a key or screwdriver at a fastener), `ADJUSTMENT` (a hand or tool at an adjuster), `HAND` (a hand placing or holding the part); the scope attribute `access_purpose` of the row |
| `needed` | `AT_PLACEMENT` (while the item is set, in the plan's order) or `ASSEMBLED` (with every part in place) |
| `note` | optional text |

The region is your statement; nothing about it is inferred. A region of an item the plan revision does not hold is
`NOT_EVALUATED` `ACCESS_ITEM_NOT_IN_PLAN`; without a plan, `NO_ASSEMBLY_PLAN`. A region of a part placed at a turned
pose other than about the vertical counts as the box around it (`details.region_box` `BOX_AROUND_TURNED_REGION`).

### ISO 10110 form indications

`form.indication` in the requirements file, and `form` in the lens spec, hold the text of ISO 10110-5:
`3/A(B/C) RMSx < D; λ = E`. The checker converts its irregularity B to nanometres and uses it as the PV tolerance, with
the definition `IRREGULARITY`. The row's message, and the measured value in `dfx.md`, show the conversion:

```text
Surface form PV tolerance: tighter than the precision grade: 136.5175 nm does not meet >= 158.2 nm
(SCR.FORM_PV.PRECISION.CONVENTIONAL, ADVISORY). '3/ 2(0.5)' states B = 0.5 fringe spacings of 546.07 nm / 2 =
136.5175 nm PV (wavelength not stated: the ISO 10110-5 default).
```

| Term | Reading |
| --- | --- |
| a number without a unit | fringe spacings; one is half the test wavelength of surface height |
| a number with `nm` or `µm` | surface height, no wavelength needed |
| `λ = E` | the test wavelength in nm; 546.07 nm when absent. The 2015 edition wants it stated: state it |
| A | the power (sagitta) deviation, reported apart. It is not added to B and not turned into a radius tolerance |
| B | the peak-to-valley irregularity. With A = 0 it covers the whole deviation, so the definition is `TOTAL` |
| C, `RMSt`, `RMSi`, `RMSa` | reported in nm. An RMS value never becomes a PV: the ratio depends on the error's shape |

`details.requirement.reading` in `dfx.json` holds the text as read, the same indication in nanometres and the
wavelength. A text that gives no PV is `NOT_EVALUATED`, and the message says why:

- `NO_PV_TOLERANCE`: B is a dash or zero, or the tolerance holds for every small field, `(all Ø 20)`.
- `UNINTERPRETED_DECLARATION`: the text is not read. Examples are waves (`λ/4`, which may mean surface or wavefront),
  the cylindric form `3/AX;AY(B)`, numbers with and without a unit in one text, and `1,000`, where the comma may be a
  decimal or a thousands separator.

The readings come from the sample pages of the
[1996](https://cdn.standards.iteh.ai/samples/18091/bab82f9168ac4fd0ad94e9fc3c170fca/ISO-10110-5-1996.pdf),
[2007](https://cdn.standards.iteh.ai/samples/42362/31fa7cfd527c4bd58d500c06e15ab7c1/ISO-10110-5-2007.pdf) and
[2015](https://cdn.standards.iteh.ai/samples/57566/28b8c4d8e74f405ebe2f2a23b9d7db6d/ISO-10110-5-2015.pdf) editions and
from [lecture slides of the University of Arizona](https://wp.optics.arizona.edu/visualopticslab/wp-content/uploads/sites/52/2016/08/Section5Slides.pdf).
The 2026 edition was not read. Python code can use the reader and writer alone: `os_optics_kit.iso10110` (`parse_form`,
`in_nanometres`, `format_form`; `reading` for every [code from `0/` to `6/`](cad.md#iso-10110-texts)).

### Other texts of the lens spec

`spec_texts` in `dfx.json`, and a table in `dfx.md`, list the `0/`, `1/`, `2/`, `4/`, `5/` and `6/` texts of `--spec` with what each
[states in fixed units](cad.md#iso-10110-texts), or why it is not read. The roughness is listed as written. Two of the numbers can
be compared with a limit:

| Metric | From | Not to be compared with |
| --- | --- | --- |
| `centring_tilt_arcsec` | the surface tilt of `4/` | a beam deviation or an edge thickness difference |
| `imperfection_size_mm` | the size of `5/`, the square root of the largest imperfection's area | a scratch-dig number |

The bundled profile has no rule for either: its public sources state no limit for these two quantities, or do not say which quantity
their number is. State what your shop can do in an overlay. This one flags a request tighter than 1 arcmin:

```json
{
  "schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
  "profile_id": "my-shop", "profile_version": "1", "status": "SUPPLIER_STATED",
  "sources": [{"source_id": "SHOP", "title": "Centring statement", "publisher": "My shop", "evidence_type": "USER_DECLARATION"}],
  "rules": [{"rule_id": "SHOP.TILT", "family": "DFM", "metric": "centring_tilt_arcsec", "comparator": ">=",
             "title": "Surface tilt tighter than the shop holds"}],
  "limits": [{"limit_id": "SHOP.TILT.1", "rule_id": "SHOP.TILT", "scope": {}, "value": "1", "unit": "arcmin",
              "policy": "ADVISORY", "basis": "SUPPLIER_STATED", "source_refs": ["SHOP"]}]
}
```

A text that is not read is then `NOT_EVALUATED` with the reason `UNINTERPRETED_DECLARATION`. So is a visibility class such as `5/T3`,
which states no size (`NO_IMPERFECTION_SIZE`).

### Chamfers and polishing overrun

Both are optional and stated per surface. A design that states neither gets the same rows as before.

`chamfer` is the protective chamfer where the surface meets the cylindrical edge:
`{"width_mm": "0.3", "angle_deg": "45"}`, or `"none"` for an edge stated to have none. The spec of `cad export` has the
same field, which `check --spec` reads. It means what the drawing's callout says: `width_mm` is the width of the
chamfer's face and `angle_deg` its angle to the optical surface where the two meet. So 0.3 mm at 45° takes
0.3 sin 45° = 0.212 mm off the edge of a plane face, a little more or less on a curved one.

- **What it is deducted from:** the edge thickness (`edge_thickness_mm`), then what the chamfers leave of the
  cylindrical edge, and the minimum thickness, searched over the chamfered section. The details list each chamfer with
  its source, its length along the edge (`axial_mm`) and across the surface (`radial_mm`).
- **What it is not deducted from:** the oversize blank, which is not chamfered yet, the clear-aperture margin and the
  surface domains. The edge thickness on the `cad export` drawing and in the `export manufacturing` table is also the
  one before chamfering.
- It is deducted at its nominal width. The spec's `width_tolerance_mm` is not added. State the largest width to screen
  the worst case.
- Only round, rotationally symmetric parts are modelled. On another part, or where the chamfer would not meet both the
  surface and the edge, the row is `BOUNDED` from above by the thickness without the chamfer
  (`CHAMFER_NOT_MODELLED`): a limit above that thickness still fails, and none passes.
- `public-screening` limits the finished edge only for `CNC_ASPHERE` and `PRECISION_GLASS_MOLDING` (`FAB.ET.MIN`). It
  checks a conventionally polished lens on its oversize blank and has no rule for the minimum thickness, so a chamfer on
  an all-spherical lens changes no row there. [Your own profile](#your-own-limits) can add these limits.
- `bevel_width_mm` of `dfx pose` is another quantity: the radial width of a bevel on an explicit rim.

`polishing_overrun_mm` is how far the polishing tool runs beyond the clear aperture, measured radially. It adds the
domain `OVERRUN`, from the axis to the clear radius plus this width, with the same metrics as `CLEAR` and `MACHINED`
(`L1/S1@OVERRUN`). An overrun past the outline continues the surface's formula, as on an oversize blank, and the details
say by how much (`beyond_outline_mm`). One that leaves the surface's own edge for the flat annulus is
`OUT_OF_MODEL_SCOPE` (`OVERRUN_BEYOND_SURFACE`).

`public-screening` states no limits for `OVERRUN`, so its rows are `NOT_EVALUATED` `NO_LIMIT_IN_SCOPE` and give the
measured values only. To decide them, add limit rows with `domain` `OVERRUN` in [your own profile](#your-own-limits).

## The bundled profile

`public-screening` 2026.12.4 uses public data and carries no supplier approval. Each limit is a published typical
capability, a published instrument range or a stated screening assumption, with its sources; a derived row
(`DERIVED_SCREENING`) states the assumption it rests on. It carries no expanded uncertainty, so the `T / (2U)` rule
is `NOT_EVALUATED` until you add one. Rows marked `DISABLED` are scopes with no public source; they give no row and
show in coverage.

[Forbes (2011), §1](https://opg.optica.org/oe/fulltext.cfm?uri=oe-19-10-9923) attributes the 2 µm/mm slope
reference in `FAB.DEPART_SLOPE.MAX.SUBAPERTURE` to Kumler. Both citations describe the same evidence.
Section 2 estimates fringe density from RMS normal-departure slope. The Kit screens the peak radial
derivative of axial departure. The departures in Fig. 5 depend on the interferometer settings and
provide no additional limit for `FAB.DEPART.MAX`.

The screening rows (`SCR.*`: centre thickness, outline, radius, form and slope-error tolerances) are scoped to
`element_shape` `ROUND`: every cited source tabulates round lenses. A rectangular element's requests are
`NOT_EVALUATED` `NO_LIMIT_IN_SCOPE` until you add a row from a source for rectangular parts.

Limits are scoped by process. `CONVENTIONAL_POLISHING` is the default for `PLANE` and `SPHERE`, `CNC_ASPHERE` for
`CONIC` and `EVEN_ASPHERE`; `MRF_FINISHING`, `PRECISION_GLASS_MOLDING` and `ASPHERE_POLISH_IN` apply only through
`--process`, which forces one process on every measurement. Diamond turning is not in this glass-lens profile.

```bash
os-optics-kit dfx profile show --format md --out profile.md
```

## Use a tolerance row in a sampling study

Use `dfx profile tolerance` with the usual `--profile` and `--overlay` options, or call
`os_optics_kit.dfx.tolerance.tolerance_spec(profile, spec, mapping)` with an effective profile.
Prepare an independent tolerance spec with its seed, sample count and parameter edits. Leave out
`distribution` only for the parameters to fill. Pick an enabled centre thickness, outline or vertex
radius tolerance row for each. Check its scope against the part and the process and check that the
edit changes the intended dimension. The converter reads the named rows without inspecting a Project.

For example, put this mapping in `map.json` for a length parameter `R1` with a stated nominal radius.
The hard uniform band is an illustrative assumption. No distribution is selected by default.

```json
{"parameters":{"R1":{"limit_id":"SCR.RADIUS_TOL.PRECISION.CONVENTIONAL","center_offset":0}},
 "by_basis":{"PUBLISHED_TYPICAL":{"kind":"uniform","coverage":"hard"}}}
```

`center_offset` is the band centre relative to nominal in parameter units. State it even for a
symmetric band. Radius percentages scale with the absolute nominal radius. A nominal of 32.73212 mm
and 0.1% give a half-band of 0.03273212 mm. To use a truncated normal, give the basis a model such as
`{"kind":"normal","coverage_sigma":2,"truncate_sigma":4}`. This example sets sigma to half the
half-band and truncates at four sigma from the centre. Choose both numbers from your own assumptions.

Run `dfx profile tolerance spec.json --mapping map.json --out filled.json`. Use `filled.json`
with `tolerance` as usual. To check just the draws, use `--draw-only` and then `tolerance --verify-seed`
on the study directory. The filled spec, sampling record and summary preserve `dfx_assumptions`,
including the profile digest, scope, sources and chosen mapping. Regenerate the spec after editing
parameters. The reported PASS fraction applies to the simulated offsets under those assumptions.

## Your own limits

Export the effective profile as CSV tables, edit them in a spreadsheet and use the directory, or import it to JSON:

```bash
os-optics-kit dfx profile export --out my-profile
os-optics-kit dfx profile validate my-profile
os-optics-kit dfx profile import my-profile --out mine.json
os-optics-kit dfx check docs/examples/dfx/project.json --profile my-profile --out dfx-mine
```

The tables are `profile.csv` (`field,value`), `sources.csv`, `processes.csv`, `methods.csv`, `method_specs.csv`,
`method_configurations.csv` (one row per method and configuration, with `envelope_*` columns), `rules.csv` and
`limits.csv` (UTF-8 with BOM; `|` separates list items; an empty cell is absent). In `methods.csv`,
`expanded_uncertainty_applies_to` holds `attribute=predicate` pairs separated by `;` (for example
`surface_shape=CONIC|EVEN_ASPHERE;test_diameter_mm=[0,40]`) and `expanded_uncertainty_subjects` a `|` list.
`PROFILE.md` is a generated view and never read. Export, import and export again is byte-identical. Import refuses
an unknown or missing column, an unknown file or a malformed cell (`TABLE_INVALID`, with file, row and column). An
export of an earlier Kit without the `coating_kind` column still imports.

- An edited export is a complete `BASE` profile: use it with `--profile`. When you change limits, set `status` in
  `profile.csv` and the changed rows' `basis` to `USER_DEFINED` or `SUPPLIER_STATED`; a `PUBLIC_SCREENING` layer
  may hold neither, nor any expanded uncertainty (`PUBLIC_STATUS_MISMATCH`).
- An overlay (`kind` `OVERLAY`, its own `profile_id`, status `USER_DEFINED` or `SUPPLIER_STATED`) holds only what it
  changes: each entry replaces the base's entry of the same id whole, new ids are added. As a table directory it
  holds `profile.csv` and the tables it changes; as JSON, the lists it changes. Several `--overlay` are layered in
  order. `dfx profile validate` checks an overlay on the bundled profile (`--base` for another).
- `dfx profile export --overlay ...` writes the merged profile as one `BASE` with the last layer's status; the
  public-screening notice of a public layer whose rows survive is carried into its `statement`.
- A limit row: `limit_id`, `rule_id`, a scope (enum attributes `A|B`, number attributes intervals such as `[10,200]`
  or `[25,)`, a single value as `[1,1]`; empty constrains nothing), `value`, `unit`, `policy`, `basis`, `source_refs`, `assumption`, `note`.
  The most specific row whose scope the measurement meets applies. When a row at least as specific depends on an
  attribute the measurement lacks, the row is `NOT_EVALUATED` `SCOPE_ATTRIBUTE_UNKNOWN` rather than falling back to
  a more general limit. A row that is not `DISABLED` cites a declared source.
- Some scope attributes are part of what a limit means (`defining_scope` in `dfx metrics`). A row that is not
  `DISABLED` must state them, or the profile is refused with the row's path (exit 4):
  - A slope-error row states the one window its value holds for in `slope_window_mm`, as `[w,w]` (the bundled rows
    `[1,1]`). A row without it is refused `DEFINITION_NOT_STATED`, a range such as `[1,)` `DEFINITION_NOT_SINGLE`:
    slope errors over different windows cannot be scaled to each other. To screen requests over another window, add a
    row for that window from a source that states it, for example `process` `CNC_ASPHERE`, `slope_window_mm`
    `[100,100]`.
  - A form-PV row states `form_definition`: `IRREGULARITY`, `TOTAL`, or `IRREGULARITY|TOTAL` when its source's value
    holds for both.
- `policy`: `HARD` (a miss is `FAIL`), `ADVISORY` (`ADVISORY`), `MANUAL` (`MANUAL_REVIEW`), `DISABLED` (not
  evaluated; listed in coverage).

## Worked example: hard to make, hard to assemble

The case [dfx-review](../../cases/dfx-review/README.md) is a two-lens condenser whose optical target is met and whose glass
is a poor candidate for manufacture. Its page runs `dfx check` on the saved run with the retaining rings of its barrel
and shows the rows it gets.

## Worked example: made, but not verifiable

`docs/examples/dfx/` holds a plano-convex conic asphere in N-BK7 (`project.json`: R 50 mm, conic −0.1, centre
thickness 6 mm, clear aperture Ø36 mm, outline Ø40 mm), its requirements (`requirements.json`: centre thickness
±0.05 mm, outline +0/−0.025 mm, S1 form 0.7 µm PV irregularity) and a user overlay (`user-uncertainty.json`) that
gives the non-contact scanning profilometer method (LUPHOScan class) a user-qualified expanded uncertainty
U = 100 nm, k = 2, stated to apply to conic and even aspheric surfaces tested over up to Ø40 mm (`applies_to`).

```bash
os-optics-kit dfx check docs/examples/dfx/project.json --requirements docs/examples/dfx/requirements.json \
  --family dfm,dft --out dfx-example
```

Both families are selected; DFA appears in coverage only. Summary from `dfx.md`:

| family | rows | status | PASS | NOT_EVALUATED | NOT_APPLICABLE |
| --- | --- | --- | --- | --- | --- |
| DFM | 27 | UNKNOWN | 15 | 3 | 9 |
| DFT | 6 | UNKNOWN | 4 | 1 | 1 |

Every measured DFM row passes, for example edge thickness 1.84459 mm ≥ 1.0 mm, departure slope 1.95054 µm/mm ≤
2 µm/mm over the machined domain, form PV 700 nm ≥ 632.8 nm (the precision-grade typical), all under `CNC_ASPHERE`.
The other three, two on the angles of incidence and one on the mount, are `NOT_EVALUATED`: the Project alone holds no
traced rays and no mount.
The DFT rows of S1:

| rule | measured | limit | outcome | reason |
| --- | --- | --- | --- | --- |
| `DFT.FORM_METHOD.STANDARD` | 2 count in [2, 6] | ≥ 1 | PASS | |
| `DFT.FORM_METHOD.ANY` | 2 count in [2, 7] | ≥ 1 | PASS | |
| `DFT.FORM_TUR.MIN` | `MISSING_INPUT` | | NOT_EVALUATED | `NO_QUALIFIED_UNCERTAINTY` |

Two areal methods, the 3D profilometers, can reach the surface geometrically. The counts are intervals because the
non-null Fizeau and the three stitching methods are undetermined (their public departure limits name no reference
sphere, or their slope range depends on the transmission sphere), and so is the CGH null. The public profile states
no uncertainty, so whether any of them can verify 0.7 µm PV is not evaluated. With the overlay:

```bash
os-optics-kit dfx check docs/examples/dfx/project.json --requirements docs/examples/dfx/requirements.json \
  --family dfm,dft --overlay docs/examples/dfx/user-uncertainty.json --out dfx-example-u
```

| rule | measured | limit | outcome | reason |
| --- | --- | --- | --- | --- |
| `DFT.FORM_TUR.MIN` | 3.5 | ≥ 4 (`MANUAL`) | MANUAL_REVIEW | `LIMIT_NOT_MET` |

T / (2U) = 700 nm / 200 nm = 3.5, below the 4:1 rule. The glass can be made while DFT cannot verify the specification with
this method: relax the form tolerance, qualify a better method, or accept a lower ratio by review. The report's
profile is now `my-metrology` 1, `USER_DEFINED`, layered on `public-screening`. Both runs exit 0; add
`--fail-on unknown` to make either exit 1.
