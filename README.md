# os-optics-kit

**Tools, engine-reproducible cases and an agent skill for OS Optics.**

English · [简体中文](https://github.com/JunLin615/os-optics-kit/blob/main/README.zh-CN.md)

[![PyPI](https://img.shields.io/pypi/v/os-optics-kit.svg)](https://pypi.org/project/os-optics-kit/)
[![Python](https://img.shields.io/pypi/pyversions/os-optics-kit.svg)](https://pypi.org/project/os-optics-kit/)

os-optics-kit builds on the [OS Optics](https://github.com/JunLin615/os-optics) engine. It provides one command,
`os-optics-kit`, with tools that edit Projects by ID, sweep parameters, compare saved runs, plot, report, render
presentation-grade 3D figures, estimate sensitivity and tolerance, run independent evaluations as resumable studies in
parallel worker processes, select catalog parts, analyze detector measurements, measure slanted-edge SFR and prepare
presentation material; a
collection of cases, designs
that rerun on the engine and compare with their recorded outcome; and one vendor-neutral agent skill,
`optical-design`, that any coding agent can load: an entry page that routes to a compact reference for each tool and
to worked workflows.

| Name | Where | Contents |
| --- | --- | --- |
| [`os-optics`](https://pypi.org/project/os-optics/) | PyPI | The engine: optical catalog, simulation, results and 3D view |
| [`os-optics-kit`](https://pypi.org/project/os-optics-kit/) | PyPI | Tools, cases and the agent skill built on the engine |
| [`os-optics`](https://github.com/JunLin615/os-optics) | GitHub | Engine source, tests, documentation and discussions |
| [`os-optics-kit`](https://github.com/JunLin615/os-optics-kit) | GitHub | This repository: tools, cases, the agent skill and contributions |
| [`os-optics-lens`](https://github.com/JunLin615/os-optics-lens) | GitHub, PyPI | Published lens prescriptions as starting points for a lens design (`python -m pip install os-optics-lens`); the skill's `workflows/lens-starting-point.md` |
| [`os-optics-lc`](https://github.com/JunLin615/os-optics-lc) | GitHub, PyPI | Optional liquid-crystal cell physics for an LCOS phase modulator (`python -m pip install os-optics-lc`): a computed response table for `os-optics-kit modulator`. Not needed for typical SLM work, never for a DMD. [Which package](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/modulator.md#which-package) |
| [`os-mech`](https://github.com/JunLin615/os-mech) | GitHub | Optional CAD solid checks in a separate process. [Find clipped rays in 3D and recheck a wider bore](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/mechanical.md). |
| [`os-render`](https://github.com/JunLin615/os-render) | GitHub | Optional local rendering in a separate process. [Compare measured clips, inspect aspheres and light a Studio product still](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/render3d.md). |

**[Agent guide](https://github.com/JunLin615/os-optics-kit/blob/main/AGENT_GUIDE.md) · [Local viewer](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/viewer.md) · [Requirements, solutions, nodes](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/requirements-and-solutions.md) · [Design studies](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/workflows.md) · [Zoom studies](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/zoom.md) · [CAD import and export](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/cad.md) · [Lens barrels](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/barrel.md) · [DFX screening](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/dfx.md) · [Measurements](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/measurements.md) · [SFR](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/sfr.md) · [Independent evaluation](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/independent-evaluation.md) · [Presentation](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/presentation.md) · [External tools](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/interop.md) · [Workflow recipes](https://github.com/JunLin615/os-optics-kit/blob/main/docs/workflow-recipes.md) · [Contributing](https://github.com/JunLin615/os-optics-kit/blob/main/CONTRIBUTING.md)**

## Install

```bash
python -m pip install os-optics os-optics-kit
os-optics doctor
```

Python 3.11 or newer. Plots need the `plot` extra: `python -m pip install "os-optics-kit[plot]"`. System views and
case images come from the engine without a browser (`os-optics view RUN --no-browser --snapshot DIR --views iso`,
`--section ALL` for a lens section); the kit's presentation-grade figures (`render`, `present`) need the `render`
extra and Chrome or Chromium; MP4 animations need the `media` extra. For cases with catalog components, run
`os-optics catalog sync --release VERSION` with the `catalog` value from the case's `expected.json`.
The kit installs the CAD reader for STEP and IGES (`cadquery-ocp-novtk`, Open CASCADE) where a wheel exists
(CPython 3.11 to 3.14 on Windows x64, macOS and Linux x86_64 or aarch64). STL needs none. The engine's
[installation guide](https://github.com/JunLin615/os-optics/blob/main/docs/en/installation.md) covers virtual
environments and upgrades.

## Quick start

```bash
os-optics-kit skills list
os-optics-kit skills show infrared             # MWIR/LWIR lens design
os-optics-kit skills install --dest SKILLS_DIR
os-optics-kit cases list
os-optics-kit cases copy ideal-lens-focus --dest .
os-optics-kit cases verify ideal-lens-focus
cd ideal-lens-focus
os-optics project run project.json --out-dir run
os-optics-kit summary run
```

`skills list` prints the index of the agent skill and its references as compact JSON; `skills install` installs the
skill into the skills directory of your agent host (`SKILLS_DIR`, see [Agent skill](#agent-skill)). The cases ship
inside the package, so `cases copy` and `cases verify` work without a clone; `verify` reruns the case and compares
the run status and every target assessment with the recorded outcome. `os-optics-kit <command> --help` describes
every command.

`os-optics-kit import-prescription objective.zmx` uses the Engine installed with the Kit to write `objective.project.json`. The command accepts `.zmx`, `.seq` and `.len` files. Inspect the Project with `os-optics project check objective.project.json`. The [prescription import recipe](https://github.com/JunLin615/os-optics-kit/blob/main/docs/workflow-recipes.md#import-a-sequential-prescription) covers glass catalogs and tracing the saved design.

From a brief, run `os-optics-kit skills show design-from-scratch` for a worked native design and field test.
Run `os-optics-kit materials` to locate the offline glass library. Provision it once with
`os-optics-kit skills show materials` as a guide.
Lens guidance defaults to on. Save your preference with `os-optics-kit mode lens off` or
`os-optics-kit mode lens on`. Set `OS_OPTICS_LENS_GUIDANCE=off` or `on` for a session.
With guidance off the assistant skips Lens suggestions, searches and data unless explicitly requested.
One-off requests leave the preference unchanged. The CLI stays available.

Other starting points include a worked case for a complete, verified Project (`os-optics-kit cases list`, `cases copy`);
[os-optics-lens](https://github.com/JunLin615/os-optics-lens) for a published lens prescription (`os-optics-lens
search`, then `os-optics-lens project ID --out P.json`; `os-optics-kit skills show lens-starting-point`); or your own
.zmx, .seq or .len file with `import-prescription`.

`os-optics-kit cad import lens.step --material N-BK7 --out lens.json` writes a Project of a vendor's CAD part: its
lens on exact spheres, planes, cylinders or cones with the glass you name, its mount as an opaque solid that blocks
the beam where the metal is; `--into bench.json` adds the parts to an existing Project. The other way,
`os-optics-kit cad export design.json --lens L1 --out parts --spec spec.json` writes each chosen lens element as a
STEP solid and a toleranced ISO 10110 drawing (PDF and DXF) for a fabrication shop; tolerances come only from the
spec, and a part without them is a quotation draft that names what is missing. The
[CAD guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/cad.md) covers roles, accuracy and
limits.

## Agent skill

The kit installs as one agent skill, `optical-design`. Its entry page, `SKILL.md`, covers optical design, lens
design, optical path design and simulation, and spatial light modulators (SLM, LCOS, DMD) in English and Chinese
(镜头设计、光学设计、光路设计、光路仿真、空间光调制器), and routes the agent to a compact reference for each command
and to worked workflows, read only when a task needs them.

```bash
os-optics-kit skills install --dest SKILLS_DIR --dry-run  # what would be written, upgraded, removed or kept
os-optics-kit skills install --dest SKILLS_DIR
os-optics-kit skills show                                 # the entry, SKILL.md
os-optics-kit skills show sweep                           # one reference, tools/sweep.md
os-optics-kit skills show tolerance compensation.md       # a page of a reference
```

`skills install` writes one folder, `SKILLS_DIR/optical-design/`, and nothing else at the top of `SKILLS_DIR`:
`SKILL.md` (the only file of that name), `commands.md` and `contributed.md` (commands added with `contrib tool`),
the command references under `tools/`, workflows under `workflows/`, contribution pages under `contrib/`, and
`index.json`, which records the installed files and their hashes. Domain guides, when any ship, go under
`guides/`; none ships yet. `--only sweep,plot` checks and writes only the named references under the same entry;
references installed earlier stay installed and untouched. `--dry-run` reports the plan and writes nothing. A file
in the destination that differs from every version the kit shipped refuses the install (`DEST_FILE_DIFFERS`)
unless `--force`; a symbolic link inside `optical-design/` on the way to a planned file is refused.

Kit 0.5.0 and earlier installed one folder per tool and `SKILLS_DIR/skills.json`. `skills install` removes such a
folder only when every file in it is a file the kit shipped, unmodified, and removes the old `skills.json` once none
of its folders remains; a folder with a modified or foreign file is kept whole and reported (`legacy_kept`). Inside
`optical-design/`, files the kit no longer ships are removed when unmodified and otherwise kept and reported.

## Local live viewer

`os-optics-kit view` opens a small read-only page on loopback in your default browser and follows edits to a native
Project JSON or saved run directory in real time. It shows the 3D optical path and traced rays, the full power ledger,
execution status, observation quantities, target assessments and freshness with no `[render]`/`[plot]` extras or account.

```bash
os-optics-kit view run                     # watch a saved run directory
os-optics-kit view project.json --run run  # watch a Project and track run freshness
os-optics-kit view project.json            # geometry preview only (uncomputed)
os-optics-kit view project.json --evaluate # one-shot local run in a temp dir
```

See the [local viewer guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/viewer.md) for snapshot
consistency, stale-run protection and bilingual UI details.

## Presentation material

`os-optics-kit present` turns saved runs and studies into slide-ready material: system views, result plots,
comparison figures and animations, with an offline gallery and a portable bundle. Everything is drawn from one saved
`presentation.json`, so a new language, background, text size or figure size is a rebuild, not a new simulation.

```bash
python -m pip install "os-optics-kit[plot,render,media]"
os-optics-kit present init run --out talk --title "Focusing lens"
os-optics-kit present build talk/presentation.json
os-optics-kit present build talk/presentation.json --out talk-zh \
    --set theme.language=zh-CN --set theme.background=light --set theme.font_scale=1.3
os-optics-kit present bundle talk-zh --out talk-zh.zip
```

See the [presentation guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/presentation.md) for sizes,
fonts, comparisons, animations and handoff.

## Cases

<!-- cases:start -->
### Lens

| Case | What it shows | Domain | Scale | Catalog |
| --- | --- | --- | --- | --- |
| [achromatic-imaging](https://github.com/JunLin615/os-optics-kit/tree/main/cases/achromatic-imaging) | Three-colour imaging with a declared achromatic objective | Imaging, Dispersion, Diffraction | Small | no |
| [aspheric-lens](https://github.com/JunLin615/os-optics-kit/tree/main/cases/aspheric-lens) | Even aspheres widen the field of a five-element lens, compared at f/15.6 | Imaging, Diffraction | Medium | no |
| [cooled-mwir-imager](https://github.com/JunLin615/os-optics-kit/tree/main/cases/cooled-mwir-imager) | A cooled 3-5 µm imager with the cold stop as its aperture stop | Imaging | Medium | no |
| [cylindrical-light-sheet](https://github.com/JunLin615/os-optics-kit/tree/main/cases/cylindrical-light-sheet) | Cylindrical light-sheet thickness and range | Gaussian beams, Beam shaping | Small | no |
| [dfx-review](https://github.com/JunLin615/os-optics-kit/tree/main/cases/dfx-review) | A condenser that meets its target and is hard to make | Gaussian beams | Small | no |
| [ideal-lens-focus](https://github.com/JunLin615/os-optics-kit/tree/main/cases/ideal-lens-focus) | Gaussian focus of an ideal thin lens | Gaussian beams | Small | no |
| [interop-metasurface](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-metasurface) | Metasurface lens as a virtual component | Nanophotonics, Diffraction | Small | no |
| [midwave-infrared-imager](https://github.com/JunLin615/os-optics-kit/tree/main/cases/midwave-infrared-imager) | A five-element 3-5 µm imager with manufacturable element thicknesses | Imaging, Diffraction | Medium | no |
| [sonnar-telephoto-lens](https://github.com/JunLin615/os-optics-kit/tree/main/cases/sonnar-telephoto-lens) | Six-element Sonnar at f/2.4, measured across the full entrance pupil | Imaging, Diffraction | Medium | no |
| [three-group-zoom](https://github.com/JunLin615/os-optics-kit/tree/main/cases/three-group-zoom) | Three-group zoom with a fixed image plane | Imaging | Small | no |

### Free-space platform

| Case | What it shows | Domain | Scale | Catalog |
| --- | --- | --- | --- | --- |
| [beam-expander](https://github.com/JunLin615/os-optics-kit/tree/main/cases/beam-expander) | Catalog beam expander | Gaussian beams | Small | yes |
| [bounded-aberration-correction](https://github.com/JunLin615/os-optics-kit/tree/main/cases/bounded-aberration-correction) | Intensity-only aberration correction | Wavefront control, Diffraction | Small | no |
| [detector-measurements](https://github.com/JunLin615/os-optics-kit/tree/main/cases/detector-measurements) | Detector linearity and reference-channel normalization | Radiometry | Medium | no |
| [dmd-diffraction-orders](https://github.com/JunLin615/os-optics-kit/tree/main/cases/dmd-diffraction-orders) | Diffraction orders of a generic micromirror device | Diffraction, Beam steering | Small | no |
| [expansion-focus](https://github.com/JunLin615/os-optics-kit/tree/main/cases/expansion-focus) | Beam expansion and focusing | Gaussian beams | Small | no |
| [focus-requirement](https://github.com/JunLin615/os-optics-kit/tree/main/cases/focus-requirement) | A focusing requirement verified at a fixed work plane | Gaussian beams | Small | no |
| [interop-diffraction](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-diffraction) | Diffraction at a declared stop | Diffraction, Gaussian beams | Small | no |
| [interop-optimization](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-optimization) | External optimization and Sobol tolerance | Gaussian beams | Small | no |
| [interop-quantum](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-quantum) | Hong-Ou-Mandel interference from the linear optical network export | Quantum optics, Interference | Medium | no |
| [mirror-alignment](https://github.com/JunLin615/os-optics-kit/tree/main/cases/mirror-alignment) | Beam position and pointing after a fold mirror | Beam steering | Small | no |
| [phase-only-flat-top](https://github.com/JunLin615/os-optics-kit/tree/main/cases/phase-only-flat-top) | Circular flat-top shaping and input-width sensitivity | Beam shaping, Diffraction | Small | no |
| [polarization-control](https://github.com/JunLin615/os-optics-kit/tree/main/cases/polarization-control) | Polarization control with a half-wave plate and a polarizer | Polarization | Small | no |
| [slm-vortex-fourier](https://github.com/JunLin615/os-optics-kit/tree/main/cases/slm-vortex-fourier) | Charge +5 vortex on a generic LCOS phase modulator | Diffraction, Beam shaping | Small | no |

The classes, domains and tags are listed by `os-optics-kit cases vocabulary` and defined in the [case format](https://github.com/JunLin615/os-optics-kit/blob/main/docs/case-format.md).
<!-- cases:end -->

Each case holds `project.json` (the Project with its targets), `CASE.md` (for agents), `README.md` and
`README.zh-CN.md` illustrated with the system views the engine renders from the case's own run (recorded in
`images.json`), and `expected.json` (the verified outcome), plus its own scripts, study specs or data.
`os-optics-kit cases list --class lens` filters by class, domain, provenance, publication, scale, tag or catalog;
`os-optics-kit cases vocabulary` lists the values. See the
[case format](https://github.com/JunLin615/os-optics-kit/blob/main/docs/case-format.md).

## Tools and references

| Reference | Command | Use it to |
| --- | --- | --- |
| `tools/summary.md` | `os-optics-kit summary` | Read a saved run into one compact JSON document with an exit code per outcome |
| `tools/view.md` | `os-optics-kit view` | Open a read-only local browser viewer for a Project or saved run and follow live updates (no extras) |
| `tools/edit.md` | `os-optics-kit edit` | List a Project's objects and apply edits by ID, checked by the engine and written atomically |
| `tools/sweep.md` | `os-optics-kit sweep` | Run a parameter grid sweep, every sample saved and counted |
| `tools/compare.md` | `os-optics-kit compare` | Compare saved runs or sweep samples by target and plane ID, with freshness |
| `tools/node.md` | `os-optics-kit node` | Record designs in the design tree of a requirement: commit a Project with the metrics and evidence of its run as a node of a solution, start, abandon and choose solutions, mark milestones and the delivery, read the state of the requirement in one document, verify and reproduce nodes, then compare and check them out from any process, with JSON Schemas and a shared fixture. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/design-tree.md) |
| `guides/delivery.md` | `os-optics-kit node portfolio`, `study imaging` | [Keep and replay native portfolios](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/delivery.md) and [compare paired assemblies on one sensor](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/imaging-study.md) |
| `tools/jobs.md` | `os-optics-kit jobs` | Run Engine tasks and other numerical commands under one cumulative CPU budget, with cancellation, one retry and receipts that a host charges once. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/numerical-jobs.md) |
| `tools/requirement.md` | `os-optics-kit requirement` | List the requirements of a workspace, start one with a name and a statement, choose the current one and edit it, when working outside the OS Optics app. [How work is organised](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/requirements-and-solutions.md) |
| `tools/team.md` | `os-optics-kit team` | Run a long design as a team on any agent host: the user's requirement kept verbatim, a ledger that separates requirements, criteria, facts and views, routes, delegated tasks, kit-written briefs for fresh helpers, two-stage independent reviews and private skills. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/design-team.md) |
| `tools/plot.md` | `os-optics-kit plot` | Draw sweep curves, heatmaps, power distributions, bar charts and histograms |
| `tools/report.md` | `os-optics-kit report` | Assemble a Markdown and JSON report with counts, diagnostics and artifact hashes |
| `tools/figure.md` | `os-optics-kit figure` | Draw [editable optical sections](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/viewer.md#figure-studio) from recorded rays and export SVG, PNG or transparent layers |
| `tools/render.md` | `os-optics-kit render` | Render presentation-grade 3D figures of a run at chosen camera angles, with element framing and a manifest (needs Chrome or Chromium) |
| `tools/render3d.md` | `os-optics-kit render3d` | Render [registered sections and product stills](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/render3d.md) with OS Render. Pick surfaces, traced segments and mechanical instances. |
| `tools/present.md` | `os-optics-kit present` | Build themed views, plots, comparisons and animations from saved results, with a gallery and bundle |
| `tools/sensitivity.md` | `os-optics-kit sensitivity` | Rank design parameters by finite-difference sensitivity at two step sizes |
| `tools/tolerance.md` | `os-optics-kit tolerance` | Run a seeded tolerance study under declared distributions |
| `tools/optimize.md` | `os-optics-kit optimize` | Refine a Project's parameters within bounds (trf least squares or SLSQP) against objectives and constraints; history, margins and the best feasible Project, re-checked in a fresh session |
| `tools/study.md` | `os-optics-kit study` | Run, resume, inspect and aggregate a planned study, serially or in worker processes; plan candidate Projects |
| `tools/zoom.md` | `os-optics-kit zoom` | Solve two moving groups' positions per focal length with the focus held on a fixed image plane, as named Projects, optionally as a study. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/zoom.md) |
| `tools/candidates.md` | `os-optics-kit candidates` | List catalog products that pass explicit filters, sorted by closeness to a value |
| `tools/import-prescription.md` | `os-optics-kit import-prescription` | Convert sequential `.zmx`, `.seq` and `.len` prescriptions, one file or a directory, to native Projects with an index table and a report |
| `tools/export.md` | `os-optics-kit export zmx`, `export compare`, `export manufacturing`, `export agf` | Export a coaxial Project's whole optical system as a sequential `.zmx` subset, with the surface table it was written from and a loss log; a folded, decentred or otherwise refused system writes no `.zmx` file. `export compare` reads an exported file again and lists what differs from its source: shapes, flat rims, thicknesses, gaps, diameters, glasses, order. `export manufacturing` writes the lens manufacturing table (JSON, CSV, Markdown): the surface table joined with edge thicknesses, sags and the spec's tolerances and ISO 10110 codes, each missing field named in the loss log, with the tolerances a study simulated and an `.xlsx` workbook or a PDF on request. `export agf` writes the Project's glasses as an AGF catalog, read back by the Engine's AGF reader. `export tolerance-report` writes a tolerance budget (contributions, RSS shares, inverse tolerances), the Monte Carlo yield with a Wilson interval and the compensators from saved tolerance and sensitivity studies |
| `tools/cad.md` | `os-optics-kit cad` | Import STEP, IGES or STL parts into a Project or onto a bench: optics on exact analytic surfaces with a named glass, mounts as opaque facet solids, with a report of each body's role and accuracy; export lens elements as STEP solids with toleranced ISO 10110 drawings (PDF, DXF). [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/cad.md) |
| `tools/barrel.md` | `os-optics-kit barrel` | On request, put a provisional opaque barrel (straight or stepped, with lips and baffles) around a coaxial lens or lens group, as a separate derived Project, and measure per field and wavelength which light it takes and at which wall. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/barrel.md) |
| `tools/optical-paths.md` | `os-optics-kit optical-paths` | Export finite ray paths for assembly probes, including branches, ordered hits, sampling coverage and exclusions. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/optical-paths.md) |
| `tools/mechanical.md` | `os-optics-kit mechanical` | Check traced rays and assembly fit at a selected pose with OS Mech. Compare CAD revisions in the [3D workflow](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/mechanical.md). |
| `tools/dfx.md` | `os-optics-kit dfx` | Screen a Project's lens elements, optical bodies and assembly plan for manufacture, assembly and test (DFM, DFA, DFT) against a capability profile, opt-in and read-only: one row per rule and subject with the measured value, the limit, its policy and sources; editable profile tables. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/dfx.md) |
| `tools/measurements.md` | `os-optics-kit measurements` | Subtract backgrounds, normalize by a reference channel and fit detector CSV data |
| `tools/sfr.md` | `os-optics-kit sfr` | Measure slanted-edge SFR (ISO 12233 e-SFR) of an image, optionally beside a design MTF |
| `tools/observe.md` | `os-optics-kit observe` | Build finite arrays and choose independent checks of receiver power, path histories, off-axis sharpness, luminance and image contrast. [Guide](docs/en/observations.md) |
| `tools/image.md` | `os-optics-kit image simulate` | Simulate an angular scene with full-pupil geometric PSFs and account for energy inside and outside the detector. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/image-simulation.md) |
| `tools/mtf.md` | `os-optics-kit mtf` | Write the optical MTF of a run's imaging analysis per spectral line as a CSV, a JSON document and one figure per line, each value with its engine status |
| `tools/field-points.md` | `os-optics-kit field-points` | Build field points of a Project at angles, object heights or real image heights (turned, stop-aimed sources): chief-ray hit, CRA, first-order comparison and per-line MTF with sampled field minima |
| `tools/field.md` | `os-optics-kit field` | Read field curvature and distortion of a saved run per field point and wavelength |
| `tools/fans.md` | `os-optics-kit fans` | Read ray fans of a saved run: transverse and longitudinal aberration and OPD across the pupil per field point and wavelength |
| `tools/modulator.md` | `os-optics-kit modulator` | Pick a generic LCOS phase or DMD profile as a validated `MODULATOR` model and generate drive patterns (blaze, gratings, vortex, lens, checkerboard), quantized to levels and written as `.npy` with SHA-256; place the device in a Project facing its beam and summarize the engine's focal ring, orders or collected power. Engine and kit only; an LCOS response from liquid-crystal cell physics can optionally come from os-optics-lc, never for a DMD. [Guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/modulator.md) |
| `workflows/lens-starting-point.md` | `os-optics-lens` and `os-optics project check` | Start a lens design from a published reference layout, or study one, recording its source and the brief's own targets (needs `os-optics-lens`) |
| `workflows/run-case.md` | `os-optics-kit cases` | Find, copy, run, check and adapt a case |
| `contrib/contrib-case.md` | `os-optics-kit contrib case` | Turn a finished design into a pull-request-ready case |
| `contrib/contrib-tool.md` | `os-optics-kit contrib tool` | Package a helper as a kit command with its reference page and tests |

Each reference lives in the `optical-design` skill under `skills/optical-design/`, and its name is the file stem.
`os-optics-kit skills show NAME` prints it (`skills show sweep`, `skills show run-case`) and `skills show NAME PAGE`
one of its pages; [`skills.json`](https://github.com/JunLin615/os-optics-kit/blob/main/skills.json) indexes the
skill, its references and their files. Tools are also importable (`import os_optics_kit`), and
`python -m os_optics_kit <command>` runs the same commands.

`sweep`, `sensitivity`, `tolerance` and `study candidates` plan every evaluation before running it, take
`--workers N` (worker processes; the results equal one worker's), `--resume` and `--plan-only`, and write files that
`plot`, `report`, `compare` and `present` read without running the Engine again. See
[studies](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/studies.md).

## Version alignment

The supported os-optics range is the kit's `os-optics` dependency ([pyproject.toml](https://github.com/JunLin615/os-optics-kit/blob/main/pyproject.toml)); pip installs a matching engine with the kit.
The Engine propagates in standard air when a Project states no environment; the cases first recorded on os-optics 0.13.0 state
the vacuum they were designed in.
Each case records the engine and catalog release it was verified with ([baseline](https://github.com/JunLin615/os-optics-kit/blob/main/baseline.json)). See [case format](https://github.com/JunLin615/os-optics-kit/blob/main/docs/case-format.md) and [engine alignment](https://github.com/JunLin615/os-optics-kit/blob/main/docs/engine-alignment.md).
What each release changed: [CHANGELOG.md](https://github.com/JunLin615/os-optics-kit/blob/main/CHANGELOG.md).

## Contributing

Cases, tools, skill references, domain guides and documentation are welcome as pull requests. An agent contributes
with the user's own GitHub account: `os-optics-kit contrib case` and `os-optics-kit contrib tool` verify the
contribution and open the pull request, or stop at a bundle with the patch to submit later. See
[CONTRIBUTING.md](https://github.com/JunLin615/os-optics-kit/blob/main/CONTRIBUTING.md) and
[contributing with an agent](https://github.com/JunLin615/os-optics-kit/blob/main/docs/contributing-with-an-agent.md). Engine questions
and bug reports go to the [os-optics issue tracker](https://github.com/JunLin615/os-optics/issues).

## License

os-optics-kit is released under the [MIT License](https://github.com/JunLin615/os-optics-kit/blob/main/LICENSE). The engine, [os-optics](https://github.com/JunLin615/os-optics), is also released under the MIT License (starting from 0.14.0).
