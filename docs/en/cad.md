# CAD import and export

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/cad.md)

`os-optics-kit cad` reads a part's CAD file and writes a native os-optics Project that the engine traces with its
nonsequential ray tracer. It takes STEP (`.step`, `.stp`: AP203, AP214, AP242), IGES (`.iges`, `.igs`) and STL
(`.stl`, ASCII or binary) files, and makes two kinds of parts of them:

- **Optics** (lenses, windows, cylindrical lenses, axicons, cemented doublets, mirrors, prisms): written as the
  engine's declared optical models on the exact surfaces the CAD faces describe (planes, spheres, cylinders, cones),
  with the glass you name.
- **Mechanics** (mounts, lens tubes, irises, pinholes, posts): written as one opaque solid of planar facets that
  absorbs every ray it meets. A beam passes where the CAD part leaves an opening and stops where it meets metal.

The parts can make a Project of their own or be added to a copy of an existing Project (a bench), placed where you
say. A report beside the Project states, for every body in the file, the role it got, the surfaces and how exactly
they were established, and what was not imported and why.

## Install

`python -m pip install os-optics-kit` installs the CAD backend with the kit where a wheel exists: the
[`cadquery-ocp-novtk`](https://pypi.org/project/cadquery-ocp-novtk/) bindings of Open CASCADE, for CPython 3.11 to
3.14 on Windows x64, macOS (Apple silicon and Intel) and Linux x86_64 or aarch64 (glibc 2.28 or newer). It reads and
tessellates STEP and IGES. STL needs no backend. On other platforms STEP and IGES are refused with
`CAD_BACKEND_MISSING`; STL still works.

## Inspect a file

```bash
os-optics-kit cad inspect lens-in-mount.step --report lens-in-mount.inspect.json
```

`inspect` writes no Project. It states the file's unit (`file_unit`, `scale_to_mm`; `unit_assumed` true for STL,
which states none: `--units mm|cm|m|um|in`), its bodies (`B1`, `B2`, ... with their assembly names and paths) and,
for each body whose faces make an optic, the optic: its kind, axis and surfaces. The report lists every face (`F1`,
`F2`, ...) with its surface type, area and outward normal; use these ids for `--body` and `--reflect`.

## Import

```bash
os-optics-kit cad import lens-in-mount.step --material N-BK7 --out lens.json
os-optics project run lens.json --out-dir run
os-optics-kit summary run
os-optics-kit view lens.json --run run
```

`IMPORTED` (exit 0) writes the Project and the report (`--report`, default `lens.cad-report.json` beside `--out`).
`INCOMPLETE` (exit 2) writes the parts that imported and lists the others in `not_imported`; read their codes in the
report before using the Project. A refusal (exit 4) writes nothing and prints a JSON `error` on stderr.

A Project of its own, made from a file with a lens, gets a collimated Gaussian probe beam along the lens axis and an
observation plane at the lens's paraxial back focus (`probe` in the report; `--no-probe` leaves them out), so it runs
as written. The probe is not part of the CAD file and its component description says so. Without a lens there is no
source: add the parts to a bench instead.

### Roles

Every body gets a role: `--role ROLE` for all bodies, `--body B2=ROLE` for one.

| Role | The body becomes |
| --- | --- |
| `auto` (default) | an optic when its faces make one and you name its glass; a recognized optic without a glass is refused (`MATERIAL_REQUIRED`); any other body is mechanical |
| `auto`, with a flat plate or polyhedron among other bodies | refused (`ROLE_REQUIRED`) when `--material` names no body: a flat block may be a window, a prism or metal, so say which |
| `lens`, `window`, `prism` | a transmissive optic of the glass you name; refused when its faces make none (`OPTIC_NOT_RECOGNIZED`) |
| `mirror` | one reflecting surface (an ideal reflector: the CAD file states no coating) on the face `--reflect B1=F3` names, or the body's only curved candidate face |
| `mechanical` | part of the opaque mechanical solid |
| `ignore` | not imported (listed in the report) |

The glass is never read from the CAD file, even when the file names one: a mechanical CAD model says nothing
reliable about the glass, its dispersion or its band. Name it: `--material N-BK7` for every optic,
`--material B2=CDGM:H-K9L` for one body, a catalog name the installed catalog resolves (`--catalog FILE` for another
catalog), or a Project model material JSON file. A recognized optic that should stay opaque is
`--body B2=mechanical`.

Every binding must be used as given, or nothing is written (exit 4): a body id the file does not have is
`BODY_NOT_FOUND`, one body given two different values is `BINDING_CONFLICT`, and a material on a mirror, mechanical or
ignored body, a mirrored face on a mechanical or ignored body, a `--material` without a body that no body takes, or
a `--wavelength-nm` when no probe is added (`--no-probe`, `--into`, or no lens) is `BINDING_UNUSED`. A body you bound to a glass or a mirrored face whose faces make no optic is not imported (its
`OPTIC_*` code); it is never imported as opaque mechanics instead. In a file with a lens and a mount, `--material`
without a body leaves the mount mechanical, with the report warning `MATERIAL_NOT_APPLIED`. Material files and
`--catalog` are inputs: no output replaces them, even with `--overwrite`.

### Exact and approximate

An optic is written only from analytic surfaces. A face stored as a plane, sphere, cylinder or cone is `ANALYTIC`.
Many exporters store such faces as B-spline surfaces; one that matches a plane, sphere, cylinder or cone within
`1e-4 mm` is `RECOGNIZED`, with the largest deviation found. Anything else (an asphere or free-form face) is refused
with `OPTIC_NOT_ANALYTIC` unless `--fit-aspheres` is given; a fitted even asphere is `FITTED`, with its residual (also
measured on meridians between the fitted ones, so a face that is no surface of revolution is refused), and stays marked
as fitted. The vendor's prescription (`os-optics-kit import-prescription`) is the better source for an
asphere.

The CAD solid states no clear aperture, so each surface's aperture is its whole face. The engine's outline is a
circle or a rectangle centred on the optical axis, so the import measures, with a grid of lines along the axis, how
much of the outline each body (each element of a cemented group) leaves uncovered. More than 2% of the area inside the
optical faces' extent is refused (`OPTIC_NOT_RECOGNIZED`) rather than written with glass or a reflector where the part
has none: a flat or orientation cut, a polygonal or off-axis outline, a hole or a slot. A line that crosses every
optical surface of a lens element inside their extent must meet no other face of it, so a closed void in the glass or
an air pocket at a cemented interface counts as uncovered too. A smaller gap, and any gap only in the corners of a rectangle (protective bevels and rounds)
or outside every optical face (a flat on a flange both faces stop short of), is kept, with the warning `OUTLINE_PAST_PART` and its share; where a cylindrical lens's outline note
(`OUTLINE_APPROXIMATED`, `OUTLINE_NOT_CENTRED`) already states that area, the note carries the share instead, and
`OUTLINE_PAST_PART` states only a gap inside the lens's convex outline (a notch). Where the part is there but another face bounds an optical
surface (a flat land beside a cylindrical groove, a pocket in a mirror), or a gap too small to state for the whole
outline is a larger share of one optical face's extent (a small hole in a mirror's coated face), the model continues
the surface, with the warning `SURFACE_PAST_FACE` and its share; for a mirror, whose model is only its coated face,
more than 2% is refused. A mirror's round rim is a surface of
revolution that holds the coated face; a hole or boss elsewhere in the body is not its rim. The surfaces are written in the
order the light meets them: the axis sign whose largest component is positive, or `--axis-direction X,Y,Z` in the CAD
frame.

A chamfer or bevel at a lens rim is not modelled. When no face reaches the edge, one surface is continued to it and the
other is held flat beyond its own rim, so the model fills the chamfer. The continued surface is one that stays within
the glass's rim planes, so a mount seated on a rim meets the model where it meets the CAD glass. When no surface does
(both faces curve away from the glass, as on a biconcave lens), the report warns `EDGE_PAST_RIM` with how far the
model reaches past the rim; an overlap refused there says it may be the model's (`model_past_rim`).

Mechanics are tessellated at `--deflection MM` (default 0.05 mm, the largest distance of a facet from the CAD
face; made coarser when the facets exceed the engine's limits, stated in the report). Touching or overlapping solids
are fused into one first. A fusion can complete and still be wrong (an inside-out fragment, a body or a prong of one
left out, material where no body is), so its result is checked against the bodies before it stands for them: each
solid's volume is positive, the total lies between the largest body's volume and the bodies' sum (0.1% of the sum),
and points 0.1% of each body's box diagonal inside and outside one face in each of up to 256 faces, and on a 4 x 4 x 4
lattice inside the body, fall inside and outside the union. A feature smaller than the spacing of those points can
go unseen. When the check fails the bodies are meshed on their own, the report says why, and the bodies that then
overlap are fused again by themselves (checked the same way); a body that still overlaps another beyond the facets'
deviations is refused (`MECHANICS_OVERLAP`). The facets of every solid must enclose the volume of the bodies they name,
within twice the chord deviation times their area; otherwise the bodies are meshed on their own or refused
(`MECHANICS_NOT_SOLID`). The model states its `max_chord_deviation_mm`. An STL file states no accuracy: give
`--chord-deviation MM` (the export tolerance) or `--facets exact` for a polyhedral part whose facets are its faces.

### Add the parts to a bench

```bash
os-optics-kit cad import mount.step --into bench.json --position 0,0,40 --quaternion 1,0,0,0 --out bench-mount.json
os-optics project run bench-mount.json --out-dir run
```

`--into` adds the parts to a copy of `bench.json` (it is not changed) through the engine's Project operations, and
checks the result with the engine. `--position` and `--quaternion` place the CAD frame in the bench's design frame
(`x_bench = R(q) x_cad + p`, lengths in mm, quaternion `W,X,Y,Z`). `--name` sets the prefix of the new component ids
(default: the file name). Then a beam that meets the mount is absorbed there; a beam through its bore passes.

### Report

`<stem>.cad-report.json` (schema `os-optics-kit.cad-report`, version 1) holds:

- `bodies`: every body with its kind (`SOLID`, `CLOSED_SHELL`, `OPEN_SHELL`, `MESH`), faces, surface kinds, box,
  volume, role, and `imported` with a `code` and `message` when not.
- `elements`: every optic with its kind, model and instance ids, materials, pose, surfaces (`face_id`, `kind`,
  `basis`, `deviation_mm`, `radius_mm`, aperture) and `accuracy`.
- `mechanics`: one entry per opaque part with its bodies, triangles, planar patches traced, `deflection_mm`,
  `measured_deviation_mm`, `max_chord_deviation_mm` and notes.
- `probe`, `compute_budget` (raised when the mechanics have more planar patches than the engine traces by default)
  and `check`: the engine's check of the written Project.

## Export lens parts

`cad export` goes the other way: it takes lens elements of a Project and writes the files a fabrication shop quotes
and makes them from. For every selected glass element it writes a STEP solid of the nominal lens and one dimensioned,
toleranced drawing in two formats, PDF to print and DXF to edit, plus `export.json`:

```bash
os-optics-kit cad export design.json --lens L1 --lens UNIT/L4 --out parts --spec spec.json
```

The first argument is a Project file or a saved run directory (its `project.json`); `--configuration ID` selects
one configuration of a Project that has several.

### Selecting lenses

`--lens` takes element ids, repeated or separated by commas:

| Id | Selects |
| --- | --- |
| `L1` | a component's lens |
| `UNIT/L4` | a member of a compound unit (a cell id such as `UNIT/LA_0_1` selects its array member) |
| `D1`, `UNIT/L4` with several glass gaps | every glass of a cemented group, one part each: `D1:G1`, `D1:G2`, ... along the light |
| `D1:G2` | one glass of a cemented group |
| `UNIT` | every lens member of the unit |

An id the Project does not have refuses the request (`ELEMENT_NOT_FOUND`, with the lens ids it has); nothing is
written. An element that is not a lens (a stop, a mirror, a prism), or one whose geometry the export cannot hold,
is reported against its id as `UNSUPPORTED` with its problems, and gets no files; the other elements are exported:

| Problem | Element |
| --- | --- |
| `THIN_LENS_HAS_NO_BODY` | an ideal or tabulated thin lens: it has no surfaces or thickness |
| `SURFACE_SHAPE_UNSUPPORTED` | a Zernike, XY polynomial, biconic or toroidal surface, odd aspheric terms or an explicit flat rim finish |
| `CLEAR_APERTURE_UNSUPPORTED` | a shaped, holed or off-centre clear aperture |
| `SURFACE_NOT_TRANSMITTING` | a reflecting surface (a Mangin mirror) |
| `MATERIAL_UNSUPPORTED` | a gradient-index or birefringent medium |
| `OWN_EDGE_UNSUPPORTED`, `EDGE_SHAPE_UNSUPPORTED` | a rectangular own edge on a rotational surface, a round one on a cylindrical surface |
| `FIELD_UNSUPPORTED` | a surface or element field that this kit does not know (a newer Engine): it may change the part |
| `GLASS_BODY_INVALID`, `SURFACES_INTERSECT`, `PROFILE_UNDEFINED_INSIDE_OUTLINE` | a body that is no valid solid |
| `SURFACE_APPROXIMATION_EXCEEDS_LIMIT` | an asphere the STEP B-spline cannot hold within `--max-deviation` |
| `STEP_CHECK_FAILED` | a STEP file whose read-back disagrees with the Project (should not happen; report it) |

An element whose STEP file is right but whose drawing cannot be made is `INCOMPLETE`. It gets its checked STEP file
alone; `missing_files` names the PDF and DXF that are not there. The STEP file states no tolerance, so it is not a
production release of the part, whatever the spec holds:

| Problem | Drawing |
| --- | --- |
| `DRAWING_DOES_NOT_FIT` | its texts (long notes or values) cannot be laid out legibly on one A3 sheet; `details.layout` lists what does not fit |
| `DIMENSION_NOT_EXACT` | a toleranced callout whose nominal is not the model's exact value (should not happen; report it) |

### Diffractive surfaces, and what the files leave out

A lens with a diffractive structure is exported as its base surface plus the structure as data. The drawing has a table
per diffractive surface with the Project's exact numbers: normalization radius, phase coefficients in radians, order,
relief depth or design wavelength, blazed order and levels. `export.json` has the same under
`geometry.surfaces[].diffractive`. The STEP solid, the section views and the dimensions show the base surface only. The
STEP header and the drawing's notes say so, and the summary lists `not_in_solid: ["S2.diffractive"]`. The Project does
not say which side of the surface the relief is cut into; agree that with the shop. A production drawing also needs the
spec's `diffractive_tolerance`, and a relief stated in the Project: a phase alone, or `ideal_efficiency`, gives a
quotation draft. The files pass on what the design states. They do not show that a shop can make the structure.

Anything else the Project states of the lens that these files do not hold is listed in the element's `omitted` list in
`export.json`. Five values that may concern how the part is made are also a note on the drawing and in the summary's
`omitted`: `surface_quality`, `scatter`, `model_glass`, a model's own outer body (`design_geometry`, unless it only restates the outline) and
its `power_ratings`.

The other commands read the same base surface. `dfx check` measures it and says so in its `notices`: zones, steps and
relief depth are not checked. `export manufacturing` lists the structure per surface (in the CSV as additional columns at
the end) with a `DIFFRACTIVE_BASE_SURFACE` entry in the loss log. `export compare` compares the phase term by term, the
order and the relief.

### The manufacturing spec

A Project states nominal geometry, glass, apertures and coating performance. CAD reports material provenance
and surface quality as omissions. A model glass describes dispersion and does not identify a purchasable grade.
Specify the grade and any required imperfections and roughness in the drawing spec along with tolerances,
surface form, chamfers and part number. Supply these with `--spec`, a JSON file:

```json
{
  "schema": "os-optics-kit.lens-spec",
  "schema_version": 1,
  "defaults": {
    "revision": "A",
    "centre_thickness_tolerance": 0.05,
    "outline_tolerance": {"plus": 0, "minus": 0.05},
    "centering": "4/ 3'",
    "material": {"stress_birefringence": "0/ 20", "bubbles": "1/ 3×0.16", "inhomogeneity": "2/ 1;1"},
    "surfaces": {"*": {"form": "3/ 3(1)", "imperfections": "5/ 3×0.16", "radius_tolerance": {"percent": 0.2},
                       "chamfer": {"width_mm": 0.3, "angle_deg": 45, "width_tolerance_mm": 0.1}}}
  },
  "parts": {
    "L1": {"part_number": "OSK-1001", "title": "Biconvex lens f 50", "material": {"designation": "N-BK7 (SCHOTT)"},
           "surfaces": {"S1": {"coating": "AR 400-700 nm, Ravg < 0.5%"}, "S2": {"coating": "AR 400-700 nm, Ravg < 0.5%"}}},
    "D1:G1": {"part_number": "OSK-1002-1", "centre_thickness_tolerance": {"plus": 0.1, "minus": 0.02}}
  }
}
```

`parts` is keyed by exact element ids (one glass each); `defaults` applies to every part, and `surfaces: {"*": ...}`
to every surface (a `"*"` radius tolerance skips planes, a `"*"` coating skips cemented surfaces). A part's own value
wins over its `"*"`, then over the defaults; `null` states "not specified" and hides a default.

| Field | Meaning |
| --- | --- |
| `part_id` (in `parts` only) | the lens the entry was [written for](#the-lens-an-entry-was-written-for) |
| `part_number`, `revision`, `title` | title block; the part number also names the files (default: the element id with `/` and `:` as `-`) |
| `material` | a designation text, or `{designation, stress_birefringence (0/), bubbles (1/), inhomogeneity (2/)}` |
| `outline_tolerance`, `centre_thickness_tolerance` | a number (± mm) or `{"plus": , "minus": }` (mm); a rectangle's applies to both widths |
| `centering` | ISO 10110-6 `4/` text |
| `surfaces.S1` ..., `surfaces.front`, `surfaces.back` | per surface, by the Project's surface id or by face (`front`: the element model's first surface, which light meets first unless the component is mounted reversed; `back`: the other; one surface under one key only): `radius_tolerance` (`{"mm"}`, `{"plus","minus"}` or `{"percent"}`), `form` (`3/`), `imperfections` (`5/`), `laser_damage` (`6/`), `coating`, `chamfer` (`{"width_mm","angle_deg","width_tolerance_mm"}` or `"none"`), `roughness`, `diffractive_tolerance` (a text such as `depth ±5 %, zone radii ±2 µm`, for a diffractive surface only) |
| `notes` | texts printed under the notes |

ISO texts are kept as written and must start with their code (`3/`, `4/`, ...). Texts use the characters the drawing
prints: Windows-1252, Greek letters and Symbol-font signs (`Ø ± ° × µ λ ≤ ≥` are fine). An unknown field, a wrong
type, a negative tolerance, a tolerance that leaves a part's lower limit at zero or below (`5 ±6`, `R 50 ±60`) or
a surface the part does not have refuses the request (`SPEC_INVALID`, naming the field); a key that names no lens
element, or a cemented group as a whole, is `SPEC_PART_UNKNOWN`.

A production drawing needs: the outline and centre thickness tolerances, `4/` centering, and per surface `3/` form,
`5/` imperfections, a radius tolerance for a curved surface, a coating where the Project coats it and the relief and
tolerances of a diffractive structure. Everything else
is printed where specified and as `-` otherwise; no general tolerance is implied. A part that lacks a required value
is a **quotation draft**: its status is `QUOTATION_DRAFT`, its drawing carries a watermark, the title-block status
`QUOTATION DRAFT - NOT FOR PRODUCTION` and a "Missing production data" box naming the fields, and
`specification.missing` in `export.json` lists them. Without `--spec` every part is a draft, which is how to ask for
a first quotation.

### The lens an entry was written for

The keys of `parts` are element ids, and after an edit the same id can name another lens. State the
[part ID](#what-is-written) each entry was written for, and the kit notices:

```json
"parts": {"L1": {"part_id": "P-1A2B3C4D5E", "centre_thickness_tolerance": 0.05}}
```

`cad spec` writes the part IDs. Without `--from` it starts a spec with one entry per lens. With `--from` it takes your spec, or
a requirements file of `dfx check`, and puts each entry at the lens it was written for:

```bash
os-optics-kit cad spec design.json --out spec.json
os-optics-kit cad spec edited.json --from spec.json --out spec-new.json
```

It prints what it did with each entry: `KEPT`, `MOVED`, `RECORDED` (the entry stated no part ID: it is taken as written for the lens
that has its id now), `ADDED` (a lens without an entry), or the two that need you and make the status `INCOMPLETE` (exit 2):
`CHECK`, the lens itself has changed, and `LEFT_OUT`, the entry's lens is no longer in the design. A `MOVED` entry
needs you too when it names surfaces and its glass is now at another place in a cemented lens, or has left it: S2 can then be the
other face. The file given with `--from` is not modified.

An entry at its lens has its surfaces renamed by face: `S3` of `D1:G2` becomes `back` (`renamed` in the record). A face
stays where it is when a layer is added to or removed from a cemented lens, so an entry that names `back` keeps its values
on that face after the next `cad spec --from`. An entry that still names a surface by its id and moves to another place in
a cemented lens is left to you, as above. The requirements file of `dfx check` takes `front` and `back` in the same way.

| Command | An entry states another part ID than the lens has |
| --- | --- |
| `cad export` | refused (`SPEC_PART_MISMATCH`, exit 4, nothing written) when a lens you selected is concerned |
| `export manufacturing` | refused in the same way, for the spec and the requirements file |
| `dfx check` | a report with a notice; the entry is used at its element id all the same |

The message says which lens the entry was written for, where that lens is now, and the next step. If the lens has moved, run
`cad spec --from`. If the lens itself has changed, check the entry's values for it and then set the entry's `part_id` to the new
one. `part_id` is optional, and an entry without it is used by its element id alone.

### ISO 10110 texts

`cad export` and `export manufacturing` read each code text and state what it means in fixed units. The text itself is
always kept as written.

| Text | Read as |
| --- | --- |
| `0/20` | stress birefringence, 20 nm/cm |
| `1/3×0.16` | 3 bubbles or inclusions of size 0.16 mm (square root of the area), 0.0768 mm² in total |
| `2/3;2` | homogeneity class 3 (index variation 4 × 1e-6, peak to valley) and striae class 2 (5 % of the area); a dash: not specified |
| `3/2(0.5)` | [surface form](dfx.md#iso-10110-form-indications) in nm of surface height, with the wavelength used |
| `4/2'`, `4/1'30"(0.05) A` | surface tilt in arcsec, lateral displacement in mm, datum letter |
| `5/3×0.16; C3×0.16; L3×0.008; E0.1` | surface imperfections, coating blemishes, long scratches (width), edge chips; `5/T3` is a visibility class |
| `6/10 J/cm²; 1064 nm; 10 ns` | laser damage threshold (J/cm², W/cm² or W/cm), wavelength, pulse duration |

`00/`, `01/` and `02/` state the raw material instead of the finished part. A decimal comma or point is read.

An unclear text is not guessed: an angle without a unit (`4/ 2`), a scratch-dig pair (`5/ 60-40`), a `6/` without its pulse
duration. It is still drawn and exported as written. `cad export` lists it under `indications_not_read` with the reason, and
`export manufacturing` as `INDICATION_NOT_READ` in the loss log.

The readings rest on public sample pages: part [18](https://cdn.standards.iteh.ai/samples/68155/30bd5f782685492f82089763b9b86b54/ISO-10110-18-2018.pdf) (2018) for `0/` to `2/`, part [4](https://cdn.standards.iteh.ai/samples/21004/5234d96a447a486fb597b13358fd7880/ISO-10110-4-1997.pdf) (1997) for the striae
classes, part 7 ([1996](https://cdn.standards.iteh.ai/samples/18093/c489cc899beb427996278c46c8e35277/ISO-10110-7-1996.pdf), [2008](https://cdn.standards.iteh.ai/samples/42012/9e65d01af353448880b83b068902f2aa/ISO-10110-7-2008.pdf)) and part [17](https://cdn.standards.iteh.ai/samples/30924/05627acfbe6e4ba3968fae9e6f6910ab/ISO-10110-17-2004.pdf) (2004). The notation of `4/` comes from [lecture slides of
the University of Arizona](https://wp.optics.arizona.edu/visualopticslab/wp-content/uploads/sites/52/2016/08/Section5Slides.pdf). Newer editions of parts 6 and 7 and the newer striae classes were not read. A text that is
read does not make a part or a drawing conform to the standard.

### What is written

Each part has a **part ID**, such as `P-E681D9B5F9`. It is made from the nominal part itself: glass, thickness, outline, surfaces
with their diffractive structure, and coatings. The glass counts with its id and its refractive index data, so two Project
glasses of one name with different data give different part IDs. A coating counts with its id and its performance record: kind,
R / T bands, spectrum or angle-resolved table, phase, group delay bound and angles of incidence. How a number is written (`1.50` or
`1.5`) makes no difference. The names, valid band, absorption and thermal data of the glass, and the names, basis and value
status of the coating, are not part of it. The part ID is the same in `export.json`, on the drawing, in the STEP product's description and in the table of
`export manufacturing`. It stays when an edit renumbers the elements. A changed part gets a new one, and equal parts share one.
Files written by a development version of the kit before the index data, the diffractive structure and the coating records counted
state other IDs for the same parts: export them again before you compare, and run `cad spec --from` on a spec with part IDs.

- `<part number>.step`: the nominal solid in millimetres, in the part frame (+Z along the element's model axis from
  S1, S1's vertex at the origin; the Project may mount it reversed), with the part number as its product and the glass as its material. Planes, spheres, circular cylinders,
  pure conics (as exact conic curves turned or swept) and axicons are exact; an asphere is a B-spline within
  `--max-deviation` (default 0.0001 mm) of the exact sag, stated in `geometry.approximations` with the largest
  deviation found. A surface's own edge inside the outline is a flat annulus out to the rim, as the engine models it.
  Chamfers are not in the solid (they are on the drawing). Each file is read back before it is kept: one valid closed
  solid, its centre thickness, outline, volume and surfaces against the Project (`geometry.step_check`).
- `<part number>.pdf` and `.dxf`: the same A3 sheet at an ISO scale: the cross-section (XZ, and YZ for a cylindrical or
  rectangular part) with the optical axis and hatching; the outline diameter or widths and the centre thickness with
  their tolerances, each clear aperture `Øe`, own-edge diameters and the edge thickness as reference dimensions,
  radius callouts (`R 50 ±0.2% CX`), chamfer callouts; the ISO 10110 table (left surface, material, right surface),
  an ISO 10110-12 table for each asphere, a table for each diffractive structure, the notes and the title block (part
  number, element, material, part ID, scale,
  units, status, Project and its SHA-256, versions). Every dimension the Project states prints its exact value, never
  rounded: centre thickness, outline diameter or widths (exactly twice the stated half widths), radii, clear
  apertures and own edges. A toleranced dimension's limits are therefore the specified limits around the STEP solid's
  nominal: a 5.000049 mm thickness with `±0.00001` prints `5.000049 ±0.00001`, never `5 ±0.00001`. Only the
  computed reference edge thickness is rounded half up to 4 decimals. A toleranced callout whose nominal is not the
  model's exact value is never drawn (`DIMENSION_NOT_EXACT`). Table cells break a tolerance after its `/`
  and never inside a number; a column that holds a longer number is wider. The scale is the largest at which the whole
  sheet is legible. A sheet whose texts cannot be laid out legibly is
  `DRAWING_DOES_NOT_FIT`, and its `details.layout` names what does not fit: overlapping texts, a number wider than its
  table cell, or the views' size against the free areas of the sheet. In the DXF the part is at true size in model
  space with real DIMENSION entities that measure it. Each one carries the PDF's text, written out at the PDF's place,
  so a CAD program that regenerates a dimension cannot round its nominal. The precision and tolerance are recorded as
  overrides, and the sheet around the part is scaled by the drawing scale.
- `export.json`: per element `status`, `files` (names, SHA-256, sizes), `missing_files`, `geometry`, `drawing.callouts` (feature, text,
  value, the model's exact `nominal` (null for the computed edge thickness), tolerance and the `limits_mm` it gives),
  `specification` (missing fields, where each value came from and what each ISO 10110 text states), `omitted` and `problems`.

| Status | Exit |
| --- | --- |
| `EXPORTED`: every selected element exported for production | 0 |
| `QUOTATION_DRAFT`: all exported, some as drafts | 2 |
| `INCOMPLETE`: some elements `UNSUPPORTED`, or without their drawing (`INCOMPLETE`) | 2 |
| `NOTHING_EXPORTED`: no element could be exported | 2 |
| refused (unknown id, invalid spec, `SPEC_PART_MISMATCH`, `PART_FILE_CONFLICT` for two parts with one file name, `OUTPUT_EXISTS`) | 4 |

The same Project and spec give byte-identical files. `--overwrite` replaces an earlier export's `.step`, `.pdf`,
`.dxf` and `export.json` in `--out` and never an input.

### One table for the whole system

`cad export` draws one part at a time. For a parameter table of every lens of a coaxial system, use the same spec
(and the requirements file of `dfx check`):

```bash
os-optics-kit export manufacturing design.json --out table --spec spec.json --requirements requirements.json
```

It writes `manufacturing.json`, `manufacturing.csv` and `manufacturing.md`: one row per glass element with the Engine's
surface table values (radii, centre thickness, clear and mechanical diameters, glass, n_d, V_d), the edge thickness and
sags of the part (before chamfering), and the spec's tolerances and [ISO 10110 texts](#iso-10110-texts), as written and in
fixed units (`reading` in the JSON, the `*_converted` columns of the CSV). A form in fringe spacings names the wavelength it was
converted with, and a test diameter that the requirements file states beside a form text stands with it. A chamfer in the requirements file
replaces the spec's. Each field states its source; a field no input states
is listed in `loss-log.json` as `SPEC_FIELD_MISSING`. n_d is written only when the glass's declared validity band holds
the d line, and V_d only when it holds the d, F and C lines (vacuum wavelengths): a value extrapolated beyond the band
is left out, and its loss-log entry names the band and the missing lines. A glass with a constant index
(`CONSTANT_INDEX`, such as an imported glass that no catalog names) has no V_d. A folded or decentred system, or one
whose axis is not +Z, writes only the loss log and exits 1 (`NON_COAXIAL_POSE`), as does a system with a mirror
(`REFLECTION_UNSUPPORTED`: the Engine's surface table holds transmitting surfaces only) and a
[lens record](lens-starts.md), which is one compound unit (`COMPOUND_UNSUPPORTED`): draw the elements of an off-axis
system or a lens record with `cad export`. The rows are keyed by component instance id (`L1`, `L2:G1`), which an edit that renumbers the
components changes; the part ID stays. `--xlsx` also writes the tables and the loss log as `manufacturing.xlsx`.
`--pdf` writes `manufacturing.md` typeset on A4 landscape pages as `manufacturing.pdf`. It needs matplotlib (`pip install
"os-optics-kit[plot]"`, checked before anything is written). Every text is in one monospaced font: a column is as wide as its
longest cell or wraps, and a table that runs over a page repeats its header. A table with more columns than a
page holds is printed in parts, each with the first column and a line naming its columns; a paragraph or row taller
than a page goes on on the next. A character the font does not hold, such as a
Chinese name, prints as `?` and is listed in the loss log as `PDF_CHARACTER_REPLACED`.

With `--tolerance STUDY_DIR`, and optionally `--sensitivity STUDY_DIR`, each element also lists the parameters of a
finished [tolerance study](studies.md#tolerance-report) that perturb it: the offsets it sampled, their contribution to
each target and their share of the budget. The same rows are in `manufacturing-tolerances.csv`. Fields the study left at
nominal are listed as not simulated, and a parameter that belongs to no element is kept apart with the reason. These are
the offsets that were simulated. A drawing tolerance still has to be stated in the spec, and is missing until then.

### The glasses as an AGF catalog

```bash
os-optics-kit export agf design.json --out glasses
```

writes every glass the Project declares whose index the AGF format states exactly as `glasses.agf`: a Schott power series
(formula 1), a Sellmeier law of up to three terms (formula 2) or a Herzberger law (formula 3), on air wavelengths and relative
to air at 20 °C and 101325 Pa, as a glass copied from the catalog states it. Each record carries the Project's own coefficients,
the band (`LD`), a Schott dn/dT (`TD`) and internal transmittance rows (`IT`). The Engine reads AGF files but writes none, so
the kit writes the file and reads it back with the Engine's reader; a glass that reads back otherwise keeps the file from being
written. `loss-log.json` lists each glass with its AGF name and formula:

| Entry | Meaning |
| --- | --- |
| `AGF_INDEX_CONVENTION` (refused) | the law is on vacuum wavelengths or of the absolute index (a glass with no `index_reference`), or relative to air of other conditions: the same coefficients would state another index, and they are not refitted |
| `AGF_LAW_UNREPRESENTABLE` (refused) | a constant index, a table, a temperature Sellmeier law, a Sellmeier law of more than three terms or a power series with other exponents |
| `AGF_MEDIUM_UNREPRESENTABLE` (refused) | a crystal or a gradient index |
| `AGF_BAND_ROUNDED` | the glass's band is narrower than its law's source band: `LD` states it rounded inward to 1e-6 µm |
| `AGF_TD_REFERENCE_AIR` | the dn/dT's reference temperature is not 20 °C: an AGF reader takes `CD` relative to air at `TD`'s temperature, while the law is relative to air at 20 °C, so the index read differs by the change of the index of air (a few 1e-6 for 5 °C); the coefficients are not refitted |
| `AGF_FIELD_NOT_WRITTEN` | a scalar or extinction loss, scattering, or the temperatures a dn/dT holds for, which AGF does not state |
| `AGF_ED_NOT_STATED` | the Project states no thermal expansion, density or partial dispersion: `ED 0 0 0 0 1`, thermal expansion ignored |

A refused glass is left out and the command exits 1; with no glass written, only the loss log is written. n_d and V_d on
the `NM` line are the law's values at the d, F and C air lines. The file is ASCII with CRLF line ends. No lens program is
installed or claimed to open it.

## Check against the prescription

A vendor's CAD model and its optical prescription are separate documents and can disagree. Import both and compare
before a design decision:

```bash
os-optics-kit import-prescription lens.zmx --out lens-zmx.json
os-optics-kit cad import lens.step --material N-BK7 --out lens-cad.json
os-optics-kit export compare lens-zmx.json lens-cad.json --lens L1 --tolerance-mm 0.01 --out check
```

`export compare` lists every radius, thickness and diameter that differs by more than the tolerance, and the glass when
its index does. The paraxial focus of each Project shows what a difference does to the design.

## Check an exported file

A format can keep every radius and thickness and still lose an edge definition. The curve then runs on where the lens
has a flat rim, the glass has another smallest thickness, and the optical result does not change. Read an exported file
again before you hand it over, or after another program has saved it:

```bash
os-optics-kit export zmx design.json --out handoff
os-optics-kit export compare design.json handoff/system.zmx --out handoff-check
```

`handoff-check/comparison.md` lists the differences: per surface the shape, the clear diameter, the diameter the curve
ends at and the mechanical diameter, and the phase, order and relief of a diffractive structure; between surfaces the
centre thickness or air gap, the smallest and edge thickness of the glass and the smallest air gap; then glasses,
coatings, order and system data. A quantity only one side states is listed as not compared. Faces that cross are
listed even when both sides agree, and so is what the surface table does not hold, such as targets, detector data and
mounts. Exit 0 is `MATCH`, 1 `DIFFERENT` (or `REFUSED` for a folded or decentred system: run
[`dfx geometry`](dfx.md#walls-and-air-gaps) on both Projects instead) and 2 `INCOMPLETE`: nothing differs, but something
could not be compared. For a STEP file of one lens, import it with `cad import` and compare that Project with
`--lens ID`. Both sides are read by the same Engine, so the result does not show how another program reads the file.

## Limits

- Exact optics: planes, spheres, cylinders (cylindrical lenses), cones (axicons), and tori as the engine's toroidal
  surface when a line through the torus centre, perpendicular to its axis and fixed by another face, crosses the face
  (toroidal lenses and mirrors). A torus crossed on its own axis (a cusp, not a vertex) is refused, also with
  `--fit-aspheres`; free-form faces are refused unless fitted. Prisms are traced on their exact planar faces.
- Outlines: a circle or a rectangle centred on the optical axis. A cylindrical lens's outline is read from the body
  seen along the light, whatever its rim faces are stored as: a round rim exported as B-spline faces stays round. Its
  rectangle with chamfered or rounded corners is modelled as the rectangle (`OUTLINE_APPROXIMATED`, with how far the
  rectangle reaches past the glass), a round rim slightly off the axis as the centred circle holding it
  (`OUTLINE_NOT_CENTRED`); that note states the share of the outline's area outside the glass's convex outline (`share`,
  always present on it; a rectangle merely off the axis gets an `OUTLINE_NOT_CENTRED` note without a share). D-cut,
  polygonal and off-axis parts, a rim off the axis by more than 1% of its reach or whose centred circle leaves more
  than 2% of the area uncovered, parts with holes or slots through their optical faces, closed voids in the glass and
  air pockets at a cemented interface are refused; smaller gaps, a notch, and corner bevels of other lenses are warned
  `OUTLINE_PAST_PART`. A blind pocket or step in a lens's outer optical face is not refused: the model continues the
  surface over it, warned `SURFACE_PAST_FACE` with its share (a large pocket on the axis can even be taken as that
  optical surface); check that warning before using the result. Each element of a cemented group is
  checked on its own, so elements whose diameters differ by more than about 1% are refused. A flat on a flange counts
  toward the limit when an optical face (the plane of a plano-convex lens) spans the flange. Shares are measured on a
  grid of 64 lines across the outline (fewer across the short side of a long strip): a hole or notch smaller than a
  cell may go unseen, many such features lined up with the grid can add up unseen, and a gap near the 2% limit is
  known to about half a percent.
- An axicon has no paraxial focus: its probe plane is 50 mm behind it, and the engine reports a Gaussian beam behind a
  cone as `OUT_OF_MODEL_SCOPE` (rays and powers are still traced).
- Cemented groups: the cement layer is not modelled (stated in the model's approximations).
- Mechanics absorb on every face: no scatter, no specular reflection from metal.
- An open shell (a surface model with no inside) is neither an optic nor an opaque solid: it is not imported
  (`OPEN_SHELL`). Close it in the CAD tool and export a solid.
- Mirrors are ideal reflectors on their coated face; light through the substrate is not traced.
- A lens seated in its mount touches it. os-optics 0.15.0 checks a mechanical part as the box around its facets and
  refuses such a Project; the Kit then refuses with `ENGINE_FACET_BODIES_REQUIRED` instead of writing a Project the
  engine rejects. Import the lens and the mount separately (`--body B2=ignore`), or use an os-optics release that
  checks facet bodies exactly. The same release traces a beam through a hole in a planar face; with 0.15.0 a beam
  on a planar face with a hole may end `OUT_OF_MODEL`. There, a lens whose facets lie within the mount's chord
  deviation of the mount is reported as `OPTICAL_BODIES_CONTACT_UNDETERMINED` (a warning in `warnings` and the
  report's `check`): the facets cannot tell a seat from a small overlap or gap. A smaller `--deflection` narrows it.
