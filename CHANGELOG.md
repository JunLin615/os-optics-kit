# Changelog

Releases of os-optics-kit, newest first. Each release states the os-optics range it requires and the os-optics
version and catalog release it was verified with (`baseline.json`). A release heading is the version on PyPI and
the tag `vX.Y.Z`; `python scripts/check_repo.py` requires a section for the version in `baseline.json`. Changes
that are not in a release yet come first, under "Unreleased".

## 0.11.0

Released 2027-01-01. Kit requires `os-optics>=0.20,<0.21`, verified with os-optics 0.20.0 and catalog release
2026-12-03.1. A Kit release supports one Engine minor: use os-optics-kit 0.10.0 with os-optics 0.19. The Engine's
request schema moves from 1.14.0 to 1.15.0, so every Engine input hash changes: a run saved with os-optics 0.19.0 reads
`HISTORICAL` (`ENGINE_CHANGED`). Run the Project again before you compare it with new candidates. The catalog pin moves
from 2026-10-28.1 to 2026-12-03.1 (`os-optics catalog sync --release 2026-12-03.1`). This release adds finite-receiver
observation (`observe`), finite optical-path export, bench assembly guidance, AGF and PDF manufacturing exports,
`export compare`, provisional lens barrels, design for manufacture checks of coatings, chamfers, ISO 10110 indications,
mount openings and tool access, lens part IDs, the
cooled MWIR and DFX review cases, and a Live page that keeps its view, recomputes in the app and tells results the
Engine left open from plain passes. Exit codes of usage errors are now `BAD_ARGUMENT` (4) in every command.

### Added

- `os-optics-kit observe` measures finite emitters and receivers, off-axis images, reflection groups and viewing windows
  on a verified run, builds mirror arrays and inspects recorded paths in 3D. It can check sampling and power limits per
  observation window, project photometry over an angular interval, and compare saved flux and luminance with an
  independent repeat's uncertainty. Skill page `tools/observe.md`; guides [finite imaging](docs/en/finite-imaging.md)
  and the observation pages under `docs/en/`. Live shows a verified run's finite-receiver hits on demand, mirror
  incidence sides and declared coating fractions, and frames folded systems around their finite receivers. (#446)
- `image simulate` warns about unchecked scene sampling and reports projected sample spacing.
  Use `--source-subdivisions` to refine extended scenes at fixed angular extent and incident weight. (#429)
- `os-optics-kit optical-paths` exports finite DESIGN-frame ray segments with the assembly transform,
  branch and pupil evidence, selected surface history and exclusions. It reads ray data, system pupil traces
  or sampled light crossings, and can trace direct launches through a Project.
- The optical-design skill guides bench assembly from optical endpoints to mounted receivers, shared-board
  support choices, collision and opening checks, and a replayable Viewer handoff.
- `os-optics-kit export agf PROJECT --out DIR` writes the glasses a Project declares as an AGF glass catalog (`glasses.agf`):
  a Schott, Sellmeier (up to three terms) or Herzberger law on air wavelengths relative to air at 20 °C, with its band, a
  Schott dn/dT and internal transmittance rows, read back by the Engine's AGF reader and compared before the file is kept. A
  glass the format cannot state exactly (vacuum or absolute index convention, another law, a crystal or gradient index) is
  left out and named in the loss log (exit 1); a band, loss or field the file drops is `DEGRADED`. (#134)
- `export manufacturing --pdf` writes `manufacturing.pdf`, the Markdown table typeset on A4 landscape pages with
  matplotlib (the `plot` extra; `PLOT_EXTRA_MISSING` before anything is written without it). A character the font lacks
  prints as `?` and is listed as `PDF_CHARACTER_REPLACED`. (#134)
- A lens spec or requirements entry can name a surface by face, `front` or `back`, as well as by its surface id. A face
  stays with its face when a layer is added to or removed from a cemented lens. `cad spec --from` renames the surfaces of
  each entry at its lens by face (`renamed`), so the next edit cannot move their values to the other face. (#134)
- `os-optics-kit tolerance` names a top-level spec key it does not read (a misspelt `yield_target`, a key of
  another tool) in a `SPEC_UNKNOWN_KEYS` warning on stderr and in `spec_warnings` on stdout. Such a key had no effect
  and said nothing; it is still not refused, so specs with notes of their own keep running. (#229)
- `optimize` reports the thinnest glass and the closest air gaps of its best candidate in `best.geometry`, with optional
  limits of a DFX profile (`geometry`). They never change the search or the ranking. `dfx check` measures
  `min_air_gap_mm`.
- The figure studio's Video preset has **Export all layers**: one ZIP with the composite, optics, rays and labels as PNG files of the same size and origin. Empty layers are skipped and named. A workbench receives the ZIP when it lists `downloads: ["zip"]` in its challenge, else the PNG files one by one. **Preview on** shows a transparent figure over a checkerboard, white or dark without changing any file (#252).
- The Live result card says on a line of its own when a result is outside the model's scope or the Engine status is undetermined, apart from the targets (#248).
- The Live page says why a finished attempt shows no beam: still being checked, replaced, run folder gone, other input, or not current with the reason. Beside it is a command that recomputes the recorded Project as a new attempt. The closed Figure button gives the same reason (#250). In a workbench that lists `actions: ["recompute"]` in its challenge, **Recompute in the app** asks it to run that command (`os-optics.recompute`, answered by `os-optics.recompute.status`), and the card says whether it started, was refused, with the reason, or failed. The old card names the recomputed run once it starts and offers **Show a*N***; the recompute route also gives the command as `argv` (#250).
- Live view: **HOLD VIEW** (保持视角, key `H`) keeps the camera on the framing you chose, still open to orbit, pan and zoom, while light, results and newer versions of the same design go on. Releasing it, or going to another design, gives the camera back. Off by default (#251).
- `os-optics-kit live case style CASE [auto|optical|bench]` reads or sets how the Live page draws one design: as optics alone, or on a laboratory bench. Open pages follow in place. No Project, hash, run or design node changes. (#264)
- `os-optics-kit dfx check` reads an optional `chamfer` and `polishing_overrun_mm` per surface from the requirements file. A chamfer (the width of its face and its angle to the surface, as on the `cad export` drawing) is deducted from the edge and minimum thickness of round parts. An overrun adds the `OVERRUN` domain to the surface metrics; the bundled profile sets no limits for it. A chamfer in `--spec` is now deducted too, and `export manufacturing` prefers the requirements file's chamfer to the spec's. (#120)
- `os-optics-kit dfx profile validate` (`warnings`) and the DFX report (`notices`) name a test uncertainty whose `applies_to` excludes no surface. (#124)
- `os-optics-kit team status` shows `mandate_changes_since_review` beside `commits_since_review`, so a changed requirement is visible without a new design commit. Each review also reports `head_is_reviewed_project`, which is true again when a changed design was restored. (#190, #228)
- A requirement's record says who changed its statement (`by`, `requirement set --by user|assistant`) and keeps the first statement in `original`, which the limit of 20 revisions never drops. Earlier records stay valid without an author. (#209)
- `os-optics-kit export compare PROJECT FILE` compares an exported or re-imported file with its source Project: order, radii, diameters, thickness, air gaps, glass data, coatings, stop and aperture. It lists every difference, every value that could not be compared, faces that cross, and what the surface table does not hold. (#192, #134)
- `os-optics-kit export manufacturing` takes `--tolerance` and `--sensitivity` studies of the same Project and lists, per lens element, the perturbed parameters with their sensitivity, budget share and inverse tolerance. `--xlsx` also writes the tables as a workbook. The `export` commands accept a run directory as the Project. (#134)
- `os-optics-kit barrel generate` puts a provisional, opaque barrel (straight or stepped, with optional lips and baffles) around a coaxial lens or lens group, as a separate derived Project. The size comes from the glass, a bore that does not take the glass is refused, and the source Project is not changed. (#271)
- `os-optics-kit barrel compare` traces the same rays without and with the barrel and states, per field and wavelength, how much light is lost and at which wall. `barrel check` says whether the barrel still fits its lenses and configuration. (#271)
- `os-optics-kit summary --configuration ID` reads one configuration of a run, and `fans` reports the zones available in each fan (`fan_zones_available`). (#45)
- `dfx check` screens the light on each lens surface and the mount around it. From a saved run (`dfx check RUN`) it reads the largest angle of incidence and how far it leaves the coating's stated range. It compares the clear aperture with the mount opening (`mount_opening_diameter_mm` in the requirements file, or the mount of an assembly plan). Where the run lacks some of the rays that reach a surface, the angle is a lower bound and never passes. (#119)
- With an assembly plan, `dfx check` also reports whether each post holder, post and mount can be lowered straight to its place in the plan's order. Tool access is listed as a gap, because no input declares it. (#119)
- Case `dfx-review`: a two-lens condenser that meets its optical target and is hard to make, with the `dfx check` rows it gets. (#118)
- `dfx check` evaluates tool and adjustment access from `access_regions` in the requirements file: a box in the frame of one assembly-plan item (`item`, or `holding` an optic), its `purpose` (`TOOL`, `ADJUSTMENT`, `HAND`) and when it is `needed` (`AT_PLACEMENT`, `ASSEMBLED`). Each region is one `DFA.PLAN_ACCESS` row that counts the plan's bodies inside it, `MANUAL` above 0. A region reaching into the column a customer envelope keeps free down to the board, where the customer's own support stands, leaves the count open and never passes. Without a declared region the rule stays a `DISABLED` gap in the coverage. New scope attribute `access_purpose`; an export without its column still imports. (#119)
- `os-optics-kit node mark REF delivery` and `node commit --mark delivery` answer `criteria_changes`: every criterion that was changed or dropped since the requirement first evaluated it, with the old and new value, the node and its reason, and the result under the original criterion. Changes of the system aperture, the sources and the measurement planes are listed beside it. (#229)
- A tolerance spec may state `yield_goal` (`pass_fraction`, `stage` `as_built` or `compensated`). It is checked before any run and recorded in `summary.json` and stdout; the study judges nothing by it. Marking a design delivered (`node mark REF delivery`) now also answers `criteria_changes.studies`: how the newest tolerance study on the delivered line differs from the requirement's first in its yield goal, compensation or method (parameter distributions, samples, selected targets with their bounds as the studied Project states them, the system aperture and sources, generator, value use), the nodes where that happened, and the yield of the study with the original compensation and method and the most samples against the original goal (Wilson 95 % interval). A line without a study is `absent`. (#229)
- Skill page `workflows/delivery-depth/intake-notes.md`: example notes to the user for a production-yield request, a compact handheld design, a request that grows on the way, and the delivery. (#229)
- `os-optics-kit dfx check` reads ISO 10110-5 form indications (`3/A(B/C) RMSx < D; λ = E`) from the new `form.indication` of the requirements file. The irregularity B is the PV tolerance: a fringe spacing is half the test wavelength, 546.07 nm unless the text states one. The row shows the conversion, or says why a text gives no number. `form.text` is still never interpreted. The Python module `os_optics_kit.iso10110` reads, converts and writes these indications on its own. (#121, #134)
- The `figure` manifest lists the parts left out in `omitted`: those without a shape, and observation planes that no drawn ray reaches.
- `sweep`, `sensitivity` and `tolerance` take `"configuration"` in the spec and study that configuration of a Project. Without it, or with an unknown id, a Project with configurations is refused before any run (`CONFIGURATION_REQUIRED`, `CONFIGURATION_UNKNOWN`). Before, every sample ended in `ERROR`. `export tolerance-report` accepts the same Project file for such a study.
- `edit --describe --ids` lists the numbers of an optical model by the pointer `set_optical_model_value` takes, and the members of a compound unit. An optical model id is accepted as an id.
- `export.json` lists per element what the Project states and the files leave out (`omitted`). A surface's scatter, an outer body that differs from the lens's outline and power ratings are also noted on the drawing and in the `dfx check` notices. A surface or element field of a newer Engine that the Kit does not know is refused (`FIELD_UNSUPPORTED`). (#305)
- `node verify --repair` restores a `VERSION`, branch or `HEAD` file that a power loss left empty or unreadable, when the tree's records leave one possible content. The damaged file stays beside it as `NAME~damaged`. Where a branch may have held several nodes, or the journal lost its last event, nothing is written and the answer names the `node ref` command to choose with.
- `os_optics_kit.iso10110` reads and writes the ISO 10110 indications `0/`, `1/`, `2/`, `4/`, `5/` and `6/` beside `3/`. `export manufacturing` states each text of the lens spec as written and converted to fixed units, naming the reference wavelength of a form in fringe spacings (`reading` in the JSON, `*_converted` CSV columns, the Value column of the Markdown, an `Indications` workbook sheet). `cad export` does the same in `export.json`. A text that is unclear is kept as written and reported with the reason (`INDICATION_NOT_READ`, `indications_not_read`), never guessed. The lens spec also accepts the raw-material codes `00/`, `01/` and `02/`. No conformity with the standard is claimed (#134).
- Each lens part has a part ID made from its nominal glass, thickness, outline, surfaces and coatings. It is the same in the manufacturing table, on the drawing, in `export.json` and in the STEP product description, and it stays when elements are renumbered (#134).
- `os-optics-kit render --cut ID` opens a part such as a closed barrel along the optical axis on the side facing the camera, and `--hide ID` leaves it out. Presentation views take the same `cut` and `hide` lists. `--label-px` sets the label size. (#308)
- `os-optics-kit figure --input-mm N`, also in the figure studio, draws only the last N mm of the incoming light, so that a long object space no longer squeezes the lenses. (#308)
- The `targets` plot has a `layout`: `panels`, `table`, or `auto` (default), which draws a table when many targets make the panels too small to read. (#308)
- `dfx geometry PROJECT` prints the thinnest glass and the closest optics of a Project, without a profile. Tilted, decentred and folded lenses and mirrors are measured by the shortest distance between the bodies, with the point on each and the uncertainty (#192).
- `os-optics-kit edit` takes `transform_member`, which moves or tilts one member of a compound unit in its own axes; it also works as a study parameter. `edit --run` runs every configuration of a Project, and the least favourable outcome decides the exit. (#315)
- A lens spec or requirements entry can state the `part_id` of the lens it was written for. `cad export` and `export manufacturing` refuse a file whose entry now stands at another lens (`SPEC_PART_MISMATCH`), and `dfx check` reports it in its notices. `os-optics-kit cad spec` writes the part IDs and, with `--from`, moves the entries of an existing file to their lenses after an edit.
- `dfx check` states the ISO 10110 texts `0/`, `1/`, `2/`, `4/`, `5/` and `6/` of the lens spec in fixed units (`spec_texts`). A profile of your own can limit the centring tilt (`centring_tilt_arcsec`) and the imperfection size (`imperfection_size_mm`).
- Case `cooled-mwir-imager`: a four-element 3-5 µm F/2 imager whose aperture stop is the 10 mm cold stop of a
  320 × 256, 15 µm detector, CSH 20 mm before the focal plane, behind a warm Si window and a cold-filter substrate.
  The entrance pupil is the stop's image (`system_aperture` `FLOAT_BY_STOP`, Ø49.8 mm), every field fills the stop,
  and `results imaging` measures the full cone (image-space NA 0.239-0.242). Supersedes #49 (#47).
- Embedded Viewer pages announce `context` in `os-optics.ready`. After the workbench sends
  `os-optics.context {context_id}`, every `os-optics.selection` carries that `context_id`, so a workbench that shares
  one Viewer between conversations can refuse a selection made for an earlier focus. Nothing changes for a workbench
  that never sends it. (#328)
- The embedded Live page announces `scope-choice`: an `os-optics.select` with `user_choice: true` says that the viewer
  chose the scope in the workbench just now, so it replaces the page's own scope choice even when it names the same
  scope as before. The workbench's header can then follow the page's echoed `scope`. (#329)

### Changed

- `field-points` states the plane of its MTF in `field-points.json` (`mtf_image_plane`, `BEAM_NORMAL` by default) and
  its help and guide say how to request the detector plane (`image_plane: OBSERVATION` in `--imaging-request`). (#431)
- `cases images` checks every figure it keeps against its record before it renders the system views, and keeps the
  recorded hash instead of recording a new one for a figure it did not redraw. (#440)
- The cases and checks run on catalog release 2026-12-03.1 (`baseline.json`; it was 2026-10-28.1). Only
  `beam-expander` reads the catalog: its N-BK7 now states its bulk loss at 780 nm, so the case and its saved-run summary
  are `PASS` where they were `UNKNOWN`. (#379)
- A lens part ID counts each coating by its performance record (kind, R / T bands, spectrum or table, phase, angles of
  incidence) as well as its id: two coatings of one id with different data give different part IDs. Names, the basis and
  the status of a value do not count. Part IDs of coated parts written by a development version before this change
  differ. (#134)
- The Viewer words `SOURCE_NOT_DERIVED` as an upper bound ("Possible emission excited by untraced light, not
  derived"), and the issue code `DIFFRACTIVE_ORDER_NONPROPAGATING`, where only some rays' order fails, as "The
  followed diffraction order does not propagate for some or all rays", in English and Chinese.
- Case `cooled-mwir-imager` says that its spot targets weight the pupil by source power (a Gaussian beam, rim about
  16 % of the centre's intensity), so they read roughly 10-20 % below a uniformly filled pupil's RMS; that the cold
  filter is modelled 0.5 mm in front of the cold-stop plate; and which fields its semi-diameters were set from.
- The cold-stop guide's example command uses the real IDs of `cooled-mwir-imager` (`COOLED`, `prescription-STOP`,
  `prescription-L5`, `focal_plane`), and the infrared guide asks the designer to check, not to ask, whether an
  existing surface can carry more correction.
- The presentation guide states the trade-off of the GIF's median-cut palette: rare saturated antialiased ray edges
  can shift, and GIF files are larger; a k-means refinement was measured and left out for its cost. (#45)
- Case `midwave-infrared-imager` states that it is not a cooled-detector design (front stop, no window, cold
  filter or detector) and that its numbers are at the evaluated image-space NA 0.060 (about F/8.3), not at F/2;
  its summary no longer calls it an F/2 imager and points cooled designs to `cooled-mwir-imager` (#47).
- `field-points`, `optimize` and `mtf` refuse a missing configuration with `CONFIGURATION_REQUIRED` and an unknown one
  with `CONFIGURATION_UNKNOWN`. Usage errors of `optimize` are `BAD_ARGUMENT`. The file paths that `field-points` prints
  open from the working directory.
- Development tools: `scripts/dev_env.py` names the Engine in the Kit version when the wheel requires exactly that Engine (`X.Y.Z+git.COMMIT.engine.VERSION`), so Kit wheels of one commit built for different Engines no longer share a file name (#253).
- The Live page draws a lens design as optics alone, without a table, posts or a body for each field source, and frames its optics and rays. Interferometers and other laboratory layouts keep the bench. (#264)
- The design-team and optical-review skill pages say what a review covers, when delegated work can close and that a change of depth supersedes the strategy entry. The tolerance page suggests separate rows for traced and budget-conditioned yield. (#222)
- `os-optics-kit study imaging focus --measure` measures the missing sensor positions of one pupil density in one Engine request, up to 8 at a time. On the public probe this took about 30% less CPU time for three positions and 25 to 40% less for eight. Each position keeps its own receipt and request hash, and saved receipts stay valid. In Python: `acquire.measure_positions` and `focus(..., together=True)`. (#239)
- `render`, `present` and `figure` on Windows also find a Chrome installed for one user, and use Edge when there is no Chrome or Chromium. (#197)
- `os-optics-kit present init --animate` plays back the first target that varies over the study, and a missing matplotlib or Pillow is reported as `PLOT_EXTRA_MISSING`. (#45)
- The external comparisons of the four interop cases were rerun with os-optics 0.19.0, and the case pages and guides name the versions used. The agreement figures are unchanged, except that the metasurface pages give 5.8 % as the largest spot-radius deviation of the test set: the earlier 4.3 % left out the 1.5 degree case. (#54)
- `cad export` keeps the checked STEP file of a lens whose drawing cannot be laid out on one A3 sheet. The element is `INCOMPLETE` (it was `UNSUPPORTED` with no files), `missing_files` names the PDF and DXF, and the export is `INCOMPLETE` with exit 2.
- The bundled `public-screening` profile is 2026.12.3: `DFA.PLAN_ACCESS.ZERO` (declared access regions, `MANUAL`), and the gap row `DFA.PLAN_ACCESS.NO_REGIONS` scoped to `access_purpose` `NONE`. (#119)
- `DFA.PLAN_INSERTION` counts the envelope an assembly plan reserves for a customer part, a light source, a declared envelope or an anchored optic as a body in the way. Such a part with an envelope no longer leaves the count open. Every row lists what is not modelled (sideways, tilted and threaded insertion, lenses in a barrel or unit, an optic into its mount) and the items whose own way in is not modelled. (#119)
- Every angle-of-incidence row of `dfx check` says how far out the recorded rays reach against the clear radius (of a rectangular clear aperture: its half diagonal), in its message, `details.covers` and `dfx.md`: the angles are not extrapolated to the rest of the clear aperture. (#119)
- The bundled `public-screening` profile is 2026.12.2. A Project checked without a saved run and mount openings now has `NOT_EVALUATED` DFM rows, so its DFM status is `UNKNOWN`, and `--fail-on warning` or `unknown` exits 1. Give the data, or skip `FAB.AOI.MAX`, `FAB.AOI.RANGE` and `FAB.CA.MOUNT.MIN`.
- The tolerance, manufacturing table, CAD export and team pages link the delivery-depth rule: what nobody asked for is offered as a next step, not made. A missed criterion of the agent's own is reported as a limitation with a remedy. (#229)
- The audit page words the Engine's notices, power channels, path endings and common target issues in English and Chinese, with the exact code beside each. (#182)
- In the workbench, the Command Center's deck is as tall as its content, and its command rows and activity lanes say when a run belongs to another conversation or to none. (#183, #189)
- `dfx check --spec` uses the `3/` form text of the lens spec, which it used to carry without reading. A spec whose form rows were `NOT_EVALUATED` can now get a decision, so a `--fail-on` result can change. (#121)
- `figure` shows legend wavelengths to 0.01 nm.
- The published cases' image records name their inputs in the Engine's Project schema 1.15.0. No image changed. `cases verify` with os-optics 0.19.0 reports a different `engine_input_hash` for them, because that release still writes schema 1.14.
- `os-optics-kit fans` and `os-optics-kit field` read a saved run once instead of starting the Engine for every path, plane and wavelength: a run with ten fields takes well under a second after start-up instead of about 20-40 s, and one with 80 fields a few seconds instead of minutes. Results, refusals and file formats are unchanged. Both now use the Engine installed with the Kit, as the other commands do; an `os-optics` found on the PATH is used only when none is installed.
- Live: between calls the page states the time since the last one (`last call 12 s ago`, on its seat `last call`) instead of `thinking`, and later `waiting`. It cannot know whether the assistant is thinking or has finished. In the history strip such a gap reads `no calls for 45 s`.
- `export tolerance-report` and `export manufacturing --tolerance` budget a parameter near an extremum with its second difference, so a decentre or tilt of a centred system no longer counts as (almost) nothing.
- `tolerance` states each target's own status counts. A compensation that ends `NOT_CONVERGED` says about how many evaluations the search needs.
- `field-points` says on stdout why an MTF is unavailable, and `optimize` reports its start: whether it is feasible, why not, and what to do when it loses pupil rays.
- `--workers auto` (`study run`, `study candidates`, `sweep`, `sensitivity`, `tolerance`) times the first samples of a new study, which run one at a time, and hands the rest to at most 4 worker processes as soon as that saves time. It used to assume 0.2 s per sample, so 20 samples of about a second each ran in one process: about 23.5 s, now 12 to 14 s on the same busy machine. Fast studies stay serial. `study.json` `execution.workers_choice` records the measured seconds per sample and the number of samples measured (`measured_samples`). The number of workers also respects the peak memory of those samples. When no worker process can start (a Python script without the `__main__` guard, or read from standard input), a new study with `workers="auto"` finishes in the calling process.
- First-use errors say what is wrong and what to do next: a mistyped command names the one meant, `os-optics-kit help COMMAND` shows that command's help, a path without a run says what it is and how a run is made (a file inside a run names its folder), a file that is not JSON is named, and `edit --describe` refuses a file that is not a Project. `cases verify` adds a `note` when the design is reproduced and only the input hash recorded with the images differs. The Viewer page shows the Engine's message for the first problem of a Project, such as a mistyped key.
- `present init` gives a run much smaller than the others a view in its own framing besides the one at the common scale of the comparison. (#308)
- Labels in renders grow with the image height instead of staying at 11 px. Figures with more than eight elements keep the element names when each fits next to its element. (#308)
- `min_air_gap_mm` and the optimizer's `best.geometry` measure tilted and decentred neighbours instead of giving loose bounds, count mirrors as neighbours, and find lenses whose rims come close around a smaller lens between them. Bodies that share volume are reported as `BODIES_OVERLAP`; `not_measured` lists the optics that take part in no gap, such as prisms and stops (#192).
- Tolerance compensation searches with parabolic steps inside a bracket: 5 instead of 18 runs a sample on the expander refocus, 16 instead of 53 on the mirror alignment, for the same or a lower objective. The study records the method; `"line_search": "golden"` keeps the earlier search, and a resumed study keeps its own. The optimization page says, with measurements, to start with `slsqp` for spot objectives and to use `trf` when `rays` limits bind. (#315)
- The part ID also counts the refractive index data of the glass and the diffractive structure, so two Project glasses of one name with different data are two parts. Every part ID differs from those of earlier development versions: export again before you compare files.
- Commands print paths and names beyond ASCII as readable text on a UTF-8 stdout or stderr and in a terminal that can show them (`summary`, `plot`, `view`, `live run` and the others). A pipe or file in another encoding (GBK, the C locale) still gets JSON escapes, so the document reads the same everywhere. Saved files and `node show --project` keep their bytes.
- A command line a command's parser does not accept is `BAD_ARGUMENT` (exit 4) in every command, and so is a missing or impossible option of `plot sweep`, `edit` and `measurements`. Most gave `ValueError` before, and `render`, `live demo` and `contrib` gave `USAGE`; a program that matches those codes should accept `BAD_ARGUMENT` too. `fans` and `field` now name the wrong argument.

### Fixed

- A delivery portfolio's physical key follows the coatings that a surface names for its back or outside face
  (`back_coating_id`, `outside_coating_id`) by their definitions, as it does `coating_id`. The delivery guide explains
  how to export a portfolio whose issued key a development build computed differently. (#446, #437)
- Two writers making the first commit to the same solution can no longer mistake a newly created branch for a
  missing one when the other writer commits between the branch read and the journal read. (#353)
- Live page, **Recompute in the app**: a request stays open across a new challenge or a passing end of the
  authentication by the same workbench, so its final status is still shown. A workbench that asks the viewer to confirm
  first may answer `confirming`: the card then asks to confirm in the app and waits, instead of saying after 10 s that
  the app did not answer. (#364)
- The Viewer words every issue code of the Engine's `ErrorCode` (139 on Engine 0.19.0) in English and Chinese, in the
  targets table beside a result's codes; it showed most of them as the bare code. Each phrase follows the code's
  definition in the Engine, and a test fails when the Engine adds a code without words in both languages. (#355)
  The words of `INCOMPLETE_ENVELOPE` (a bound or not known), `ZERO_POWER` (also a route that receives no power),
  `CLIPPED` (an aperture or opaque edge) and `TARGET_SELECTION_EMPTY` (nothing of the right kind) cover every case
  the Engine uses them for. (#362)
- `dfx check` FAB.AOI: the light beside a lens smaller than the beam is matched to the branch that follows it from the
  first surface after the branch point that is not an observation plane. A monitor plane between that lens and the next
  one hid the branch: the next lens read a lower bound (`RAYS_NOT_FOLLOWED`) and its far face was not evaluated, although
  every ray was recorded. (#334)
- A serving Viewer (`view`) no longer hangs, now and then on a busy machine, when it is sent SIGTERM, Ctrl-C or
  Ctrl-Break: the stop signal's handler could wait forever for a lock the Viewer's own main thread held while it waited
  to be stopped, and the Viewer was then killed with its `--embed` endpoint descriptor left behind. (#337)
- `view --embed` installs its stop signals before it publishes its endpoint descriptor, so a host that finds the Viewer by
  that descriptor and stops it before its startup line is printed stops it cleanly; a start that fails after publishing
  (opening its live channel) retracts the descriptor and closes its server. Both left the descriptor behind. (#335)
- `export agf` no longer marks a glass `EXACT` when its Schott dn/dT is referred to another temperature than 20 °C: an
  AGF reader takes `CD` relative to air at `TD`'s reference temperature, while the law is relative to air at 20 °C, so the
  glass is `DEGRADED` (`AGF_TD_REFERENCE_AIR`, the index read differs by the change of the index of air, a few 1e-6 for
  5 °C). (#346 follow-up)
- `export manufacturing --pdf` no longer runs a block taller than a page off its bottom (a long paragraph or table row
  goes on on the next page, after the table's header) or a table with more columns than the page holds off its edge
  (it is printed in parts, each with the first column and a line naming its columns). The font is loaded from
  matplotlib's own files, not looked up by name, and text with `$` signs is printed as written. (#134 follow-up)
- Only `export manufacturing --pdf` prepares a matplotlib folder among the `export` commands: `export zmx`,
  `export tolerance-report` and the others no longer make `.os-optics/cache/matplotlib` in a bound workspace (kit#213,
  #350 follow-up).
- `os-optics-kit sweep` and `os-optics-kit sensitivity` name a top-level spec key they do not read in a
  `SPEC_UNKNOWN_KEYS` warning on stderr and in `spec_warnings`, as `tolerance` does; such a key had no effect and said
  nothing. (#345 follow-up)
- A tree Viewer whose process namespace is unknown (no `/proc`) no longer records `"process_namespace": null`, whose
  preview folder no later Viewer removed; a folder of an older Kit, or with an unknown namespace, is removed after a week
  unchanged only when the process it names has ended, so an idle older Viewer keeps its folder. (#345 follow-up)
- An error's `where` never names a folder of the user's: a Kit or Engine frame is named relative to its package, another
  frame relative to its import root only when that root holds its package, else by its bare file name (an import root
  of `/home` gave `someuser/proj/bug.py`).
- The Live result card no longer reopens "Recompute in the app" silently when the connection to the app was reset (a
  timed-out config check too) while it may still be recomputing: it says so ("Check before pressing again") and keeps
  the button. (#331 follow-up)
- `dfx check`'s access count takes the column below a turned customer envelope as the Engine reserves it, under the
  world-aligned box around the turned envelope, not under its own yawed footprint. (#338 follow-up)
- `front` in a lens spec is described as the element model's first surface, which light meets first unless the
  component is mounted reversed; the reference layout of the lens workflow names the image circle its source states.
- Every command refuses an input inside a folder this process may not look into as `READ_DENIED`, naming that
  folder, on Python 3.11-3.14: specs, Projects, run, study and jobs directories, catalogs, imaging documents,
  profiles, prescriptions, CAD parts, requirement statements, team journals, presentation specs and contribution
  bundles. On 3.14 most of them answered `INPUT_NOT_FOUND`, `STUDY_NOT_PLANNED`, `RUN_UNREADABLE`, `SPEC_NOT_FOUND`,
  `TEAM_NOT_FOUND` or `PROFILE_UNKNOWN`; on every version `fans` answered `ENGINE_RESULTS_FAILED`, `field`,
  `field-points`, `modulator place` and `set-pattern` `PROJECT_UNREADABLE`, `mtf --imaging` `IMAGING_INVALID`, `sfr`
  `INPUT_UNREADABLE`, `optimize` `SPEC_INVALID`, `render` `RUN_UNREADABLE`, `requirement new --statement-file`
  `INPUT_NOT_FOUND`, and `contrib` printed a traceback. (#354)
- A file of the wrong kind is refused as such whether this process may read it or not: a regular file `cases` under
  `cases --root R` is `BAD_ARGUMENT`, a folder `.os-optics/VERSION` is no tree (`TREE_NOT_FOUND`), not
  `READ_DENIED`. A FIFO or a device given as a run (or as the `manifest.json` beside a file given as one) is refused
  without being opened; it blocked until a writer came. (#358)
- Live feed on Python 3.11: a script that ends with a `SystemExit` whose code the Kit cannot see (a console script's
  `sys.exit(main())`, a `raise SystemExit(64)`) ends its attempt with an unknown exit code (`exit_code` null,
  `exit_code_known` false) instead of 0, or stays failed (exit code 4, `exit_code_known` false) after a failed last
  evaluation; a script that ends normally after catching a `SystemExit` ends with 0 instead of that code. Under
  `python -i` or in a REPL the code is the one `sys.exit` noted, else unknown. (#336)
- Live feed: an exception typed at the prompt of `python -i` or a REPL no longer gives the attempt exit code 1 when
  the session goes on and exits 0; the Kit's `sys.excepthook` notes no code in an interactive session. A console
  the script opens (`code.interact`) leaves the script's own exception and exit code as they were. (#362)
- Live feed: three more exit codes of a script's attempt are the process's own. On Python 3.13 a `SyntaxError` typed in
  a console the script opens (`code.interact`) no longer gives exit code 1 when the script then ends with 0. On Python
  3.11 an uncaught `KeyboardInterrupt` lets the process die by SIGINT again (130 in a shell): a module the Kit
  imported at exit made it exit with 1 (as it did under the Kit's exit watch of Python 3.11 on any Python). Under
  `python -i` a `sys.exit` that leaves the script is no exit code, since the session goes on to its prompt: the
  attempt ends with what the session ends with (a later `sys.exit`, 0 at a plain end of input, unknown before Python
  3.12); before Python 3.12 a `sys.exit` caught at the prompt is none either. (#365)
- Live feed: more exit codes of a script's attempt are the process's own (#367). Under `python -i` or in a REPL on
  Python 3.12 and later, a session whose input ends right after a statement that a `KeyboardInterrupt` ended (Ctrl-C,
  a typed `raise KeyboardInterrupt`) ends with 130, as Python dies by SIGINT there, instead of 0; a later statement
  undoes that, as in Python. Before Python 3.12, a `sys.exit(4)` in a file that the script of `python -i` runs with
  `runpy.run_path` is no exit code (the session goes on). With `PYTHONINSPECT` and a terminal for input, which opens
  the prompt after the script as `-i` does (also when the script sets it), a `sys.exit` that leaves the script or an
  exception there no longer gives exit code 1 when the session then exits 0.
- On Python 3.11 the Live feed drops a caught `sys.exit` code when the same prompt statement fails and the
  session reaches EOF. If a script catches the exit and raises a new `SystemExit`, the new code counts.
  Re-raising the original exception preserves its code. (#367)
- Live feed: on Python 3.14 an interactive session's attempt no longer gets a wrong exit code (#367). Python 3.14's
  patch releases differ in how a session ends after a `KeyboardInterrupt` it shows itself, or after a `sys.exit` at
  the prompt of the REPL that follows a script (3.14.6 and 3.14.11 do not agree), so the Kit records the code as
  unknown there; it noted 0 after a later statement, 130 after a caught one, and 5 for a `sys.exit(5)` the REPL ended
  with 1.
- On Python 3.14, a run, a design tree or a `cases --root` folder this process may not look into is refused as
  `READ_DENIED` again (`figure`, `compare`, `summary`, `node`, `cases`), not as a missing run (`INPUT_NOT_FOUND`,
  `RUN_NOT_READABLE`), a missing tree (`TREE_NOT_FOUND`) or a folder without cases (`BAD_ARGUMENT`): from 3.14
  `Path.exists`, `is_file` and `is_dir` answer False there instead of raising `PermissionError`.
- The modulator guide and `modulator --help` no longer say that one order bound for both axes is always refused on
  `dmd-diffraction-orders` (`--orders 8,1 --max-order 40`): os-optics 0.19.0 refuses that table
  (`MODULATOR_FIELD_GRID_TOO_LARGE`), and an Engine that takes a large order table one lattice period at a time
  (os-optics#172) gives the same strongest order (32, -4) at 0.20716. `--max-order 40,6` stays the documented bound.
- The `where` of an unexpected error no longer names a frame by its whole path when the command was started from
  a drive root (`/`, `C:\`): a drive root is no import root, and such a frame reads as its bare file name. (#197)
- An Engine refusal (`LocalRunError`, whose problems carry the codes) reports no `where` again: only an exception
  with neither a code nor a document of its own is a bug to locate. (#197)
- `live run` on Windows: any failure to put the Engine in its kill-on-close job (such as a `ctypes.ArgumentError`,
  which is no `OSError`) leaves the Engine running on its own, as before the job, and the job call now sits inside
  the block that stops the Engine should the wrapper fail. (#197)
- A tree Viewer's preview folder records the process namespace of the Viewer that made it, and a later Viewer
  removes it only from the same namespace: two containers that share `/tmp` and a host name no longer remove each
  other's live preview folders. A record of the earlier build, which names no namespace, goes by its age, as a
  folder with no record does. (#197)
- The original result of a delivery's criteria ranks no study as one of the delivered Project when the delivered
  node records no Project hash. (#229)
- The Viewer's audit page words the Engine's newer ledger and path-end codes in English and Chinese: light in
  untraced diffraction orders (`UNTRACED_DIFFRACTION_ORDERS`), emission not derived (`SOURCE_NOT_DERIVED`), a followed
  diffraction order that does not propagate (`DIFFRACTIVE_ORDER_NONPROPAGATING`) and light that leaves an element
  through its side (`LEFT_THROUGH_SIDE`). A test without a browser checks that every sink and path end has words.

- Windows: a `live run` that is killed (Task Manager, `TerminateProcess`) now takes its Engine with it, through a
  job object that ends the Engine with its wrapper, so no Engine is left writing a run directory whose lock is
  released (#148).
- A tree Viewer that was ended without its own cleanup leaves its `os-optics-kit-view-tree-*` preview folder to the
  next tree Viewer, which removes the folders of Viewers that have ended (#197).
- Where pip may not download (`PIP_NO_INDEX`, as in an offline installation), `CAPTURE_NOT_INSTALLED` says how to
  install Playwright from a folder of wheels instead of advising a `pip install` that cannot work (#197).
- An unexpected error (an exception without a code of its own) says where it was raised (`where`: the innermost frame
  and the innermost frame of the Kit), so that a report that shows only the JSON error can be located (#197).
- The Live feed sees a new attempt whose `stream.json` was written within the same tick of the file clock as the
  previous one (on Windows often 15.6 ms) at the same size: a replaced record is told by its file identity too (#220).
- On Windows, an embedded Viewer for a workspace on a drive that keeps no access control (exFAT, FAT32, many network
  shares) is refused with the way round in its message: `--endpoint-file` in a new folder on an NTFS drive (#197).
- `field`, `fans` and `mtf` compare each chief ray's surfaces with the on-axis field's (`chief_ray_path`). A ray that
  passes beside a lens and still reaches the plane is named with the surfaces it missed (`CHIEF_RAY_PATH_DIFFERS`), and
  `field` gives it no distortion or focus. `field --allow-other-paths` keeps the values for a system whose fields take
  different paths by design.
- `mtf`, `field-points` and MTF constraints find a requested frequency that the Engine stores with 9 significant digits,
  such as the Nyquist frequency of a 3.4 um pixel. They reported it as `FREQUENCY_NOT_SAMPLED`.
- `mtf` no longer counts a clipped line as missing when the request leaves out its wavelength, gives lines with similar
  source names separate figures, and counts curves whose convergence was not checked. `sfr --design` names a design
  curve that did not converge.
- A command whose output is one file refuses an existing folder with `OUTPUT_IS_DIRECTORY` before it computes anything.
  `field` printed a traceback and other commands a bare system error.
- Gallery, animation, modulator pattern and CAD import files are written under a name of their own and moved into place.
  Two processes can write the same file, a file held open for a moment on Windows is retried, and a failed write leaves
  nothing behind. A bundle that cannot replace the earlier one puts it back.
- The open viewer frames the whole design again when a new revision moves or adds parts and the reader has not moved the
  camera. It kept the earlier frame, so parts could sit off screen. The note shown while a revision loads now follows a
  language switch, and an edit of a Project with a stale run no longer reads that run's scene again each time.
- On Linux and macOS a run directory stays `RUN_DIR_BUSY` while an Engine runs on after its `live run` was killed, and on
  a file system that ignores case (macOS by default) `R1` and `r1` are one directory.
- Ctrl-C while a finished run is being recorded in the design tree keeps the run's exit code and gives a
  `NODE_NOT_RECORDED` warning with the command that records it. Publishing a run no longer reads the records of every
  earlier run of the channel.
- An ordinary run that a host feeds or publishes to the Live page is no longer dropped when its edit started from content
  that is gone. Its version has no parent and says that its ancestry is unknown. `live run` still refuses such an edit.
- A Live case created before its requirement had a solution belongs to the first solution that runs it, so another
  solution gets its own case.
- `field-points` compares a finite object with the paraxial chief ray's height on the plane, also on a defocused one. An
  image height beyond the field ends with the reason its chief ray was lost and the largest height reached.
  `evaluated.derivation` records the spectrum of the copies. `--overwrite` removes the run and imaging documents that an
  earlier `field-points` left when the new request writes none.
- `optimize` refuses a spec that cannot work before it evaluates anything, with `SPEC_INVALID` and the path: an op that
  cannot be applied, an unknown observation, component, source or member, an imaging request the Engine rejects, or
  `trf` tolerances that are all below machine epsilon. Derivatives near a bound divide by the displacement applied.
- Development tools: `scripts/released_viewer_check.py` removes the empty directories it made when its preparation fails, and reports a record it cannot write as `SETUP_ERROR` with exit status 4. It also compares `data-requirement-outcome` and requires that the page carries its camera across revisions (#74, #70).
- The figure studio keeps the line weight, size and switches last set for Paper, Article and Video when changing between them. **Reset** returns the current figure to its preset's defaults and leaves the other presets. Changing the section no longer brings back an earlier preset or line weight (#249).
- A finished run without declared targets no longer shows a check mark or "met" in the Live view. The card says **Computation finished · no acceptance target set**, or **Earlier run finished** while a later attempt runs or has failed. Tabs, seats, version tree, history and design tree show it in a neutral tone (#248).
- An open `view --tree` follows the workspace's current requirement. When a new requirement gets its first node, or `requirement use` chooses another one that has a node, the page shows that requirement's tree without a restart (#204).
- The first `/api/tree/artifact` request on a big, just-opened design tree no longer waits for every node file to be read and checked (#203).
- Projects that read modulator patterns from files keep them when `edit`, `field-points`, `optimize`, `architecture` or `cad import --into` writes a copy in another folder, and in every sample of a sweep, sensitivity, tolerance or candidate study. A missing or changed pattern file is reported with its name and the folder searched (#97).
- A sweep or candidate study in which every sample ends in ERROR reports `NO_RESULT` with exit code 4 instead of `COMPLETED`, or `NO_FEASIBLE` for a constrained sweep (#97).
- A recorded run that cannot be shown gets the state `not-current` with its reason (`result_reasons`) instead of staying pending. An attempt with no Project left answers 404 `PROJECT_UNAVAILABLE` instead of an endless 503, and a verified result that fails a later check is withdrawn (#147).
- The local viewer asks the browser for a process of its own (`Origin-Agent-Cluster`), so that a page embedding it can stay responsive while the viewer or the Live page prepares a heavy scene.
- `os-optics-kit dfx check` reports a surface extreme as `BOUNDED` instead of `EXACT` where rounding noise near a vertical tangent dominates it, and analyses each surface and domain radius once per check. (#125, #126)
- Live page, light theme: a thin traced ray keeps a contrast of 3:1 along its path also where it crosses glass.
- `project_changes_since_start` of a team review stays known when a node that a branch or HEAD moved through was collected: the design tree's `ref` and `head` events now record the Project. (#228)
- `os-optics-kit requirement set` keeps earlier revisions exactly as they are, including members a host added and entries the Kit cannot read. (#209)
- `os-optics-kit study imaging`: a profile number too large for a float gives `IMAGING_INVALID`, `batch` without a size names `--count`, a wavelength of incident weight 0 no longer stops a measurement with the Engine, and a modulus just above 1 near zero frequency no longer makes the receipt invalid. (#240)
- The access check of a team delivery compares the content of its ledger, so an edit that keeps the file's size and times is noticed. (#240)
- The embedded Viewer on Windows: a start no longer asks the port of a Viewer whose process has ended, and asks a port that refuses only once. Ctrl-Break stops a serving Viewer cleanly, so its descriptor and temporary folders are removed. (#197)
- A `view --live` that fails to start no longer marks the folder's live channel, which sent later runs there instead of to the workspace's channel. `view --tree` makes its temporary folder only for the first node preview. (#197)
- `os-optics-kit skills list`, `skills show` and `contrib` print UTF-8 like `cases`. They ended in a `UnicodeEncodeError` where stdout uses a codec without Chinese characters, such as piped output on a Western Windows.
- `os-optics-kit zoom` marches past an anchor that lies on another branch. When the next anchor agrees, the samples between are verified, and the anchor passed over stays `BRANCH_MISMATCH` with `confirmed_past`. (#51)
- `fans --imaging` keeps the fans when the run cannot be described, `NO_FANS` carries the refused and unreached paths, and `field` tells a path that left the system from one that ended before the plane. (#45)
- A compensated tolerance study refuses an evaluator that would skip the compensation before it writes a plan, an integer beyond the float range is `SPEC_INVALID`, and an exact curve below an MTF floor decides the constraint. (#45)
- `compare --project` and `edit --run` treat a run whose edited record cannot be read as `HISTORICAL` with `RUN_UNVERIFIED`. (#45)
- A GIF of `present` keeps the light-grey rims of elements on a white background: its frames take a median-cut palette, which no longer merges those rims into the background. (#45)
- Live: a workspace that was moved or imported keeps its results. Its runs are found where the workspace lies now, a run that was really replaced still shows as replaced, and the older folder is only read. (#184)
- Live feed: a script's attempt ends after a minute without an evaluation, or with the exit code of its process. The `multiprocessing` workers of a script share its one attempt, which counts their evaluations also when a `Pool` stops them. A folder's channel takes the work of that folder and the folders directly in it only, and `commands.jsonl` is bounded: at 1 MiB it becomes `commands.1.jsonl`. (#220)
- The `interop-quantum` case runs again. Its window glass now states that it is assumed lossless in bulk, which the Engine's network export needs; its four layouts with a window were refused as `OUT_OF_MODEL_SCOPE`. (#86)
- `cad export` draws small and strongly curved lenses it refused with `DRAWING_DOES_NOT_FIT`. The scale is the largest at which the whole sheet is legible, the ISO 10110 table gives a long radius the width it needs, and the dimension texts and radius leaders of very small parts keep clear of each other.
- On a `cad export` drawing, the radius leader of a concave surface reaches it from the air side where there is room, instead of through the glass of the rim.
- The `achromatic-imaging` case says that `studies/sensitivity_imaging.json` runs only through its `workflow.py`, and the refusal of a study parameter without `ops` says when a spec may leave them out.
- The embedded Live page's `os-optics.ready` names the layout in force when it is sent. A layout the host set while the page still read its example list was reported as the earlier one.
- Drawing a result plot no longer changes the Matplotlib settings of the Python process, so a later figure in the same process does not depend on an earlier one. (#244)
- Returning to the Command Center, or reloading the page, shows a result the tab has already shown at once instead of replaying its close-ups. (#187)
- The banner over another conversation's result stays readable in narrow workbench panes instead of breaking into single letters over the stage. (#189)
- Live page: Diagnostics no longer shows a scrollbar when its content fits, a seat's name stays clear of the word "thinking", and the assistant's name on command rows follows the language. (#183, #220)
- Case `aspheric-lens` names the aperture of its figures. The Strehl ratios, spots, MTF and targets are computed with 1.6 mm radius beams, which is f/15.6, not at the lens's f/3.5 stop; the title, both pages, the case sheet and the figures now say so. A new section compares both designs with the stop filled (`studies/full-stop-request.json`): the aspheres keep their advantage off axis, and neither version is a corrected f/3.5 lens. No recorded value changed. (#299)
- The case sheet of `sonnar-telephoto-lens` says that its two spot targets read the 2 mm waist beams (about f/21), not the filled f/2.4 pupil.
- `render` and `present` show prisms, gratings, SLMs and DMDs in the default `optics` framing. Imported mechanics and beam-dump markers stay hidden.
- `figure` draws a bench in the XY plane as seen from above (+Z). A bench longer along Y was drawn as its mirror image. A layout saved before keeps its names and frame, and its labels are placed again.
- `figure` draws gratings, acousto-optic deflectors, Faraday rotators, variable ND filters, mirrors with a hole and off-axis curved mirrors, and accepts systems with a detector marker. These ended in an error.
- `figure` shows the image plane of a telescope with a central obstruction. It was left out because the chief ray stops at the secondary mirror.
- `figure` handles very large lenses: a 1 m objective takes seconds where the browser ran out of memory.
- The power plot keeps the scale of the source when a plane receives nothing, has only an upper bound or has no value, and shows the bound.
- Live: an attempt marked verified always comes with its result. For a moment, or for good on an older attempt, it could show the running preview or no snapshot instead. A run committed with `node commit --run` in a moved or copied workspace is linked to its Live attempt again.
- `live run`: Ctrl-Break on Windows now ends the attempt (exit 130) and removes the private copy beside the Project (not yet run on Windows). Engine output in another code page, such as GBK, names your Project file and not that copy.
- The metasurface example's step 4 counts the 1.5 degree test case in `test_max_abs`, and its field-angle rows state the relative focus error.
- `modulator place`: light that leaves a DMD along the face normal reads 0 degrees off it. Depending on how the platform rounds, it could read about 1e-6 degrees, which also failed a test on some computers.
- Live page in the workbench: in a narrow or crowded pane the design tabs no longer run over one another or get cut off at the top. The strip scrolls, and in the narrowest panes a name takes at most two lines.
- Live page in the workbench: the banner over a reference result no longer covers the seats and the result in a narrow pane; they start under it. The tag that says whose a seat or a result is stays inside its column, and the line for folded seats no longer lies over the seats.
- A `set_optical_model_value` edit, also in a study or an optimization, that moves or thickens a member of a lens record no longer fails with `MEMBER_OUTSIDE_ENVELOPE`: a derived envelope follows its members. A stated envelope still refuses them.
- `field-points` measures the working f-number of a lens along any design axis, not only +Z, and through a glass that states no bulk loss.
- `export tolerance-report` no longer derives an inverse tolerance from round-off.
- A run in `RUN/configurations/ID` is compared with that configuration of the Project, so `compare --project` no longer labels a current one `HISTORICAL`.
- `cad export` carries a diffractive structure instead of dropping it: the drawing has a table with the phase, order and relief the Project states, the STEP header and the notes say that the solid is the base surface only, and `export.json` holds the same data. Without the spec's new `diffractive_tolerance`, or without a relief in the Project, the part is a quotation draft. `dfx check` says that it measures the base surface, `export manufacturing` lists the structure and `export compare` compares it. (#305)
- Live workspace: the result strip under the bench scrolls (wheel, touch, keyboard) when the frame is too short for it, and **More** beside its title points to the rest. In a narrow frame the Engine's status stands on the target count's own line, so a met count is not left in view without it. In a frame up to 420 px high as well, the toolbar's controls stay on the toolbar, and an open design tree or Diagnostics drawer keeps a usable height. (#306)
- A damaged `VERSION`, branch or `HEAD` file is reported short and escaped, with the exact command to run next. While such a branch file is damaged, the next writer no longer drops the record of an interrupted change or the cut-off last line of the journal.
- Two reviewers working in one folder no longer end up with one judgement counted twice: the guidance names judgement files after the review (`R3-initial.md`), and `team review submit` refuses a text that another review already holds (`REVIEW_JUDGEMENT_DUPLICATE`). Submitting the same text to the same review again returns the recorded submission.
- The `prompt` from `team brief` and `team review start` names the brief by its full path, so a helper working in another folder can open it. `team review history` returns such a prompt too for reviews without `--inputs`.
- `cad export` no longer refuses a lens whose product name is very long (58 characters or more), and no longer fails on a long name with accented letters.
- `cases copy` into a folder that cannot be written is refused with `WRITE_DENIED` instead of a traceback, and `skills install` uses the same refusal. `figure`, `render` and `present` report a browser that stops with a short reason instead of its whole log. Plots without a theme draw Chinese folder and parameter names instead of empty boxes.
- Wavelengths that share a path in a figure, or run closer together than a stroke, take turns along it. Before, only the last colour was visible. (#308)
- When `figure` cannot cut a system in one plane, the error gives the `os-optics-kit render` command that draws it in 3D. (#308)
- The derived envelope of a lens record follows an `architecture` mutation and a tilted member. The tolerance report binds the surfaces of a unit's members and says that its budget is uncompensated; a zero yield has a lower bound of exactly 0. Refused exports give the reason of each entry (`refused.details`), `compare` on a run with configurations names the runs to compare, and `plot` no longer warns about an empty legend. (#315)
- `export manufacturing` keeps the test diameter that a requirements file states beside a form `indication` or `text`. The JSON value of such a `text` is now an object with `test_domain` and `text`.
- A file or folder this process may not read is refused with `READ_DENIED` and the name of what is closed. `figure`, `compare`, `report`, `study`, `mtf`, `export` and others answered `WRITE_DENIED` "cannot write", or a bare `PermissionError`.
- `cases verify` reports the overall status `ERROR`, not `MISMATCH`, when no case differs but one could not be compared, such as a catalog case without its catalog. The exit code stays 1.
- `mode` with an unknown option is a refusal with exit 4 instead of a traceback.
- **Live page.** A count of met targets that the Engine leaves undetermined, or puts outside the model's scope, no longer reads as a plain pass in the tabs, seats, rows, version tree and deck: it has a dotted line under it, and its tooltip gives the Engine's words. In short frames the toolbar keeps its controls, an open Diagnostics drawer keeps a row of instruments, and a long presentation result scrolls in its column. Before the first live run the page shows the `live run` command that brings a run to it. (#306)
- `cad export` knows the Engine's component field `medium` (the medium a source's light starts in). Only a source
  can state it, so it is refused as `NOT_A_LENS`, like `source_model`, instead of failing the field check.
- The lens starting-point example and its smoke follow os-optics-lens `main`: the reference record
  `lens-713cf6863c44` is at revision 4 (its evaluation source now sits inside the admitted pupil). Its facts are
  unchanged; the snapshot holds 2817 records, 5 of which state an image circle.

## 0.10.0

Released 2026-12-24. Kit requires `os-optics>=0.19,<0.20`, verified with os-optics 0.19.0 and catalog release
2026-10-28.1. A Kit release supports one Engine minor: use os-optics-kit 0.9.0 with os-optics 0.18. os-optics 0.19.0
has request schema 1.14.0, which changes every Engine input hash: a run saved with 0.18.0 or earlier reads
`HISTORICAL` (`ENGINE_CHANGED`). Run the Project again before you compare it with new candidates. Project hashes stay
the same. This release adds delivery portfolios, imaging studies of lenses as built, metered numerical jobs,
independent evaluation of finished designs, lens starting points with recorded ancestry, physical tolerance groups,
the figure studio and a Live page that follows the traced light.

### Added

- [Edit and replay a delivery portfolio](docs/en/delivery.md) on a design tree, including replacement,
  restoration, cut membership, role decisions, optional staged reviews and host CPU receipts. Local names
  and list order never make a second copy of a lens. Capacity and CPU budget are optional. In a workspace with a team
  delivery, `view --ensure` reuses only a viewer that shows what the session may see.
- [Measure and compare lens assemblies on one sensor plane](docs/en/imaging-study.md). Measurement, focus,
  assembly errors, comparisons and pass counts each work alone with their own settings. One pupil density gives
  a reading marked as unchecked for convergence. Two example study profiles are included as data.
  `--measure` takes the readings from an installed Engine that has sensor imaging, and other producers can still
  supply receipts. The air gap between tilted lenses is proven ring by ring when their Z ranges come close.
- [Run numerical jobs under one CPU budget](docs/en/numerical-jobs.md) with `os-optics-kit jobs`. It measures each
  command, cancels and retries it once, and writes cumulative receipts for the delivery ledger. A result becomes final
  only when no earlier CPU time can still be corrected, in whatever order the host settles the executions. Linux and
  other POSIX systems.
- Evaluate finished designs offline with [independent evaluation](docs/en/independent-evaluation.md). A resumable
  queue measures anonymous native Projects once per condition and keeps failed, unsupported and unknown readings
  apart. The installed Engine can take the readings. Without a measurement function, common-sensor diffraction is
  reported as unsupported.
- Start or adapt a lens with [architecture](docs/en/lens-starts.md) and follow the donor, edits and recovery
  attempts in the design tree. [Import a prescription](docs/en/prescription-import.md) with a material map and
  inspect the saved Project, the optical prescription identity and any mechanical losses.
- Compare focus across distances at actual image heights and report aperture measurements separately in
  [field-points](docs/en/field-points.md). Read spectral and polychromatic [MTF](docs/en/mtf.md) curves.
  Compare edge illumination and absolute light collection in reports. The optional [ZOS](docs/en/zos.md)
  workflow checks existing measurements offline or uses an explicitly supplied standalone adapter.
- [Check a lens at an assembly position](docs/en/dfx.md), keep full travel and clearance limits separate,
  and [choose which checks affect a design](docs/en/constraint-policy.md). The default optimization has
  no new manufacturing thresholds. The optional [robust objective](docs/en/optimize.md) uses a fixed set
  of development samples and records candidate rechecks.
- Replay [physical tolerance groups](docs/en/physical-tolerances.md), lock [one focus per unit and condition](docs/en/locked-focus.md)
  and inspect paired gains, losses and unresolved samples with [compare](docs/en/paired-tolerance.md).
  Investigate [group effects](docs/en/sensitivity-interventions.md) and plan [temperature studies](docs/en/thermal-study.md).
- Preserve the evidence behind design methods and reviews. Reports can verify a portable evidence package.
  Case proposals retain failed predictions. [Presentations](docs/en/presentation.md) can show recorded
  ancestry, same-scale sections and measured curve envelopes.
- In the [figure studio](docs/en/viewer.md#figure-studio), turn the result on screen into a paper figure,
  a diagram for an article or aligned transparent video layers. Edit labels, compare orthogonal sections
  and enlarge traced ray crossings. Reuse the layout on new results or run `os-optics-kit figure` in batch.
- Added process-local FAREMA ablation controls, four [experiment profiles](docs/en/farema.md), and a receipt
  that keeps team journals and the first review packet tied to one experimental condition.

### Changed

- All 21 cases are verified with os-optics 0.19.0 and name it. The 61 target assessments and all 38 rendered views are
  unchanged, and 19 cases give the same numbers as with 0.18.0. In `aspheric-lens` and `sonnar-telephoto-lens` the
  traced beams agree to rounding, and the upper bound on the power at the image plane, which includes light the trace
  does not follow, moves by less than 0.4 %.
- The guides no longer ask for an Engine built from source: os-optics 0.19.0 has the polychromatic transfer, the
  prescription options and the sensor imaging that they use.
- [Studies](docs/en/studies.md) check saved runs against their requests on resume, distinguish command exits
  from sample and target outcomes, and account for resource usage and retries. Summaries and the viewer keep
  unavailable power readings explicit. Windows descriptor readers retry short sharing conflicts.
- Live follows the traced polylines through reflections, prisms and splitters. The travelling front, the
  follow camera and the detector marks share the same distance along each branch. A folded bench waits for
  traced rays, while a straight bench can show a subdued preview during a run.
- Live renders coated glass, retaining rings, individual supports and table contact shadows in both themes.
  It limits repeated light on common paths and at the detector. A virtual observation used exclusively by
  secondary rays is omitted from the main-path view. The Engine records and displayed measurements are unchanged.
- The workspace opens with the full stage. **Diagnostics** shows session history (04) together with the
  commands, activity and rate panels. Light presentation uses a continuous deck. Progress travels around the
  optical bench in presentation mode.
- A sampled pupil can now show a waist between optical surfaces. Reflections meet on their projected
  footprints, even where a ray continues in another branch. The viewer loads independent display settings
  for both themes from `live-appearance.json`. Dashboard traces, fills, rate bars, grids and task animations
  use `live-instruments.json`. Numeric adjustments alone run focused CI checks.
- Shared tools follow a [design principle for independent use](CONTRIBUTING.md#design-for-independent-use-and-composition),
  with a review criterion for contributions.

### Limits

- `os-optics-kit jobs` needs Linux or another POSIX system. It measures each command as a whole: a nominal check that a
  tolerance command runs by itself has no charge of its own. A CPU rate limit is enforced only where the kernel offers
  it, and the receipts say which boundary was in force.
- `study imaging --measure` covers refracting lenses with plane, spherical, conic or even aspheric faces and a physical
  stop. Other systems give `UNSUPPORTED`. Glass loss needs transmittance data in the catalog release.
- The supplied study profiles are example data. None of them is a certified specification.
- Some measurements depend on the Project and the installed Engine. The commands name missing support and unavailable
  values. Offline workflows need no commercial software.

## 0.9.0

Released 2026-12-22. Kit requires `os-optics>=0.18,<0.19`, verified with os-optics 0.18.0 and catalog release
2026-10-28.1. A Kit release supports one Engine minor: use os-optics-kit 0.8.0 with os-optics 0.17. os-optics 0.18.0
leaves every Engine input hash unchanged (a run saved with 0.17.0 reads CURRENT, with `engine_build_matches` false)
and adds the monitor-provider hook the Kit's Live feed registers with, and the light and dark themes of its viewer
page. This release brings Live activity for any agent's work (scripts, runs, lookups and analyses on the Live page,
the thinking pulse and 04, the history strip), requirements and solutions in the design tree, the Live workspace
embedded in the OS Optics workbench, review provenance in `team status`, the delivery-depth workflow, and fixes for
Windows and sandboxed agent shells.

### Added

- What any agent does with the Engine shows on the Live page, with no setting and no OS Optics host: the Kit
  registers a monitor provider with the Engine (entry point `os_optics.monitor_providers` = `kit`,
  `os_optics_kit.live.provider:provide`), which an Engine with the hook asks for every evaluation and command that has
  no monitor of its own (its answer for a folder is kept two seconds, so a tight evaluation loop pays no file lookups
  per evaluation). Once a Live channel exists for the work (`view --live` opened in the workspace now creates
  `.os-optics/live`, in a plain folder the folder's own channel; or `OS_OPTICS_KIT_LIVE_AUTO`), a script's `EvaluationSession` evaluations are one attempt per
  process labelled with the script (`python opt_asphere.py`), thinned to 8 records a second, with `evaluated` records
  that carry the count and the best so far (the most targets met, then the lowest merit; an evaluation whose declared
  targets nobody assessed is never the best, and its row says `targets not assessed` / `目标未评估` in its tooltip
  rather than `0/N`); it registers no version and never becomes a node. `os-optics project run` gets the feed `live run` gives. Lookups (`catalog`, `schema`,
  `--help`, `results`, and the Kit's own commands that publish no attempt) are lines of the channel's
  `commands.jsonl`, listed in the commands panel (`CMD`) and counted in the rate and the `Σ cmd` total. The Kit's analyses are fed where
  such a channel exists, not only under `OS_OPTICS_KIT_LIVE_AUTO`. Processes the Kit already feeds carry
  `OS_OPTICS_KIT_LIVE_FED` and are never fed twice. An Engine without the hook keeps today's behaviour. Guide:
  `docs/en/viewer.md` ("Any agent's work").
- The Live page shows a quiet thinking pulse between the agent's calls: `thinking, 12 s` (`思考中 12 s`) over the
  activity panel, `thinking` on the seat of the last call, `waiting` (`等待中`) after 3 minutes without a call.
- 04, the history strip of the Live page: the whole session on one axis, scaled to fit: every seat's activity as one
  smoothed curve, high where the session was busy (drawn as 02 draws its lanes), with finished runs coloured by
  targets met, nodes, milestones and deliveries, a solution's first run and the requirement's start in a row of their
  own along its top; the best so far as a step line, the gaps between calls shaded, `now` and the span. Hover names
  what is under the pointer; a click on a run or node marker selects that attempt. The hub keeps a per-second count of
  each attempt (`history` and `commands` in the live state), rebuilt from the channel when the Viewer starts. An 88 px
  row in the workspace and a 44 px band in the presentation, where the seats and results columns end above it (a thin
  line in a close-up); hidden below 360 px. Once the agent is idle (nothing running and no event for 3 minutes) the
  axis stops growing and no `now` line is drawn: the span reads `0 – 3.1 h · idle 2.0 h` (`空闲`), and the next event
  carries the axis on, the pause shaded as waiting.
- `team status` reports, for each review, `project_changes_since_start`: how many of its `commits_since_start`
  hold a Project whose hash differs from the reviewed one (`basis.project_hash`), so report or README commits right
  after a review (same Project) count 0; after a design change later commits count too, a commit restoring the
  reviewed Project counts 0, and the field is null when the basis has no Project hash or a commit's Project cannot
  be read (os-optics-harness#58). A review covers the current design while it is 0 (when it is null,
  `commits_since_start` must be 0) and `mandate_changes_since_start` is 0. Guide: `skills/optical-design/tools/team/record.md`.
- Every row of `dfx.csv` ends with a `notice` column: the profile statement and any public-screening notices, so a
  row filtered or copied in a spreadsheet still states the limits of the screening (a notice that starts with `=`,
  `+`, `-` or `@` is written as text). Guide: `docs/en/dfx.md`.
- `workflows/delivery-depth.md` in the optical-design skill (kit#216): how deep a design goes, from the user's
  intent. At intake the user's explicit requirements, the engineering assumptions the work needs and the agent's
  own optional improvements are kept apart; the agent chooses the lightest delivery that credibly meets the
  request (examples L1 quick design to L4 research, for judgment, not as checklists), says in one plain progress
  note what it will deliver and on which assumptions, names the open question before it widens the work,
  deepens only that part, and delivers once the requested outcome is supported and the applicable reviews are
  done: unmet requirements stay explicit, optional optimization does not hold up delivery. No limits, settings
  or gates. Linked from `SKILL.md` (Start here), `commands.md`, `workflows/design-team.md`,
  `workflows/design-tree.md` (Deliver) and `workflows/optical-review.md`.
- `guides/project-schema.md` in the optical-design skill: a quick reference of the Project fields a design
  writes most (targets and their metrics, environment, components and poses, declared optical models and their
  surfaces, model materials, compute budget) and where `os-optics schema project` and `os-optics capabilities`
  state the rest, so that a session no longer starts with a score of schema lookups. Linked from `SKILL.md` and
  `commands.md`; the pages it joins keep their budgets (`skills.json` and the install history regenerated).
- Requirements, solutions and milestones in the design tree. A requirement (what is to be designed) owns one tree
  and is its root; a solution is a named line of nodes answering it; a milestone is a mark on a node. Storage gains
  three things beside the tree and changes no existing format: one immutable record per solution
  (`solutions/<name>.json`), appended marks (`marks.jsonl`) and, in a requirement's registration, `name`,
  `requirement` (the full statement) and dated `revisions`, with `title` and `spec` kept for older readers.
  - `os-optics-kit requirement list|new|use|set` names and chooses the requirement of a workspace used outside a
    host; the current requirement and solution are in `.os-optics/current.json`, and every `node` command takes
    `--requirement ID|none`. Inside a host `new`, `use` and `set` are refused (`REQUIREMENT_HOST_OWNED`).
  - `node solution start NAME [--from REF|requirement] [--title T]`, `solution list`, `solution status NAME
    active|abandoned|chosen [--reason TEXT]` and `solution title`. A commit to a name without a record registers
    the solution. A name that is taken gets a suffix (`NAME-2`, ...), in `solution start` and for the first commit
    of a new solution that finds its name taken by another writer, so parallel workers are not refused.
  - `node mark REF milestone|delivery [-m MSG]` and `node unmark`. A node committed on purpose is a milestone
    (`node commit --no-mark`: it is not; `--mark delivery` also marks what was delivered). `node commit` results
    gain `solution`, `requirement`, `label` (`s1·3`: the third node of `s1`), `milestone` and `marks`.
  - `node status [--solution NAME]`: the state of a requirement in one document of bounded size: its statement,
    each solution with status, newest node, milestones, metrics per target and runs in progress.
  - `node verify [REF] [--solution NAME] [--no-engine] [--all-nodes]` checks a node, a solution or the whole tree:
    every Project and artifact against its hash, every parent, every branch and `HEAD` (`HEAD_MISSING`,
    `SOLUTION_BRANCH_MISSING` with the `node ref` that restores a lost branch), every solution record and every
    mark. It reports what it finds and exits 1 when something is wrong. Its document is bounded: at most 50
    failing nodes (`nodes_truncated`), `failures` counting them by the first check each fails; facts that are no
    damage are `notes` under `refs` and `solutions` (`HEAD_UNBORN`, `SOLUTION_FROM_MISMATCH`).
  - A tree written by an earlier kit reads without conversion: its branches are its solutions and its nodes are
    milestones. `gc` keeps solution records, marks, the node a solution starts from and every milestone (marked,
    or committed on purpose and not unmarked), also one its solution was moved back past; `node unmark` releases
    it.
  - `node log` entries name the node's `label`, `milestone`, `marks`, `auto` and `kind`, and `--limit N` lists the
    N newest (`truncated` counts the rest). `node status` marks a node no longer on its solution's line
    (`off_line`), a solution whose line is another solution's node (`shared_with`) and one whose metrics the
    document had no reads left for (`metrics_skipped`). A commit's result names `forked_from` and `shared_with`
    where they apply, and `solution start` gives `next` (and `bound` inside a host) when the next commit does not
    go to the new solution; on the workspace-wide tree of an earlier kit it points `HEAD` at it.
  - A reference that names nothing says what to give instead: "a label such as s1·3 is not a reference: give the
    node_id that 'node log SOLUTION' lists beside it (SOLUTION~N counts back from the solution's newest node)".
  - Many worker processes writing one requirement at once, on different solutions and on the same one, are covered
    by tests.
- Every finished run is a node. A run that ends with a result (exit status 0 to 3, targets met or not) and belongs
  to a requirement is committed to its solution by the Kit itself, after the solution's newest node, with its
  evidence archived and without a milestone mark; a run of content the newest node already records adds nothing.
  This holds for the runs that go through the Kit: `live run`, and the `os-optics` command and `edit --run` of a
  product that feeds its runs to the Live page (`OS_OPTICS_KIT_LIVE_AUTO`). Inside a host the requirement and
  solution are the bound ones; outside a host they are the current ones of the workspace that holds the Project
  file, whichever directory the command is started in.
  - The run names its node in one line on stderr, after its own output: `{"node": {"node_id", "label",
    "solution", "requirement", "created"}}`. Stdout of `live run` and of the product's `os-optics` is what it was
    before, byte for byte. The `{"live": ...}` line of a run of a requirement also names `design` and `solution`,
    and the hub publishes `solution` on a case, a version and an attempt, and `solutions` on a case.
  - Failed, cancelled and stale runs are not committed, and neither is a run of a Project with configurations or
    of one that names a file the tree cannot archive (no warning; the end record says why in `node_skipped`).
    Inside a host a run of a Project outside the bound workspace is no node, also with its `--out` inside it. A
    commit that fails never fails the run: `live run` warns `NODE_NOT_RECORDED` on stderr, ending with the `node
    commit <Project> --run <run> ... --no-mark` that records the run by hand, and the attempt's end record keeps
    the warning as `node_warning`. A run registered before its requirement had a solution names the one its node
    went to on its end record (`solution`). The first commit that loses the race for its solution is renamed only
    when its caller named the solution; a default or automatic one gets `REF_CHANGED` and continues the solution.
  - One case per solution on the Live page: a case belongs to the solution whose run created it (decided under
    the case's lock, so two first runs of two solutions never share it; a case written without one belongs to the
    solution of its oldest attempt that names one). A run that names no case joins only a case of its solution or
    of none, and a file a second solution runs becomes a case of that solution, so each solution's tab shows its
    own versions (the first solution keeps the file's case). An edit of a version of another solution's case whose
    base file has changed since registers a copy of that version as its base (`parent_basis` `other-case`,
    `copied_from`) instead of being refused `BASE_NOT_REGISTERED`.
  - A study (`sweep`, `sensitivity`, `tolerance`, `zoom`, `optimize`, `study run`) is one node for its result,
    never one per sample: the study's Project with its result summary archived under the new artifact role
    `study.result`. The command's output names it under `node`. A sweep, sensitivity or tolerance study finds its
    base Project as given, beside the study or in up to 8 folders above it, by its digest; found nowhere, it
    warns `NODE_NOT_RECORDED` with `reason` `BASE_PROJECT_NOT_FOUND`, whose command records the study on its own
    requirement from any folder. `optimize --commit-best` makes one node.
  - `node status` lists each solution's runs in progress under `running` (`case`, `attempt`, `started_at`, and
    `conversation` and `activity` when known).
  - A commit made on purpose of a state that a run recorded as the solution's newest node takes that node over
    (`adopted`) instead of recording the state twice.
- `os-optics-kit node reproduce REF [--keep DIR]` runs a node's design again in a private folder and compares the
  recorded metrics with the new run's. Its `status` is `REPRODUCED` (exit 0), `DIFFERENT` (exit 1; each item
  gives `recorded`, `got`, `difference`, `relative_difference`, `rule` and `same`) or `NOT_COMPARABLE` (exit 0,
  with the `reason`: no metrics, as for a node committed without a run or a study's node, another Engine build or
  catalog, files that are gone). It writes nothing to the tree.
- The design-tree panel shows the summary first: the requirement at the root with its name, statement and state;
  under it its solutions with status, counts, last activity and newest metrics; under a solution its milestones.
  The other nodes fold into one line, "N nodes", that opens in place. The chosen path is highlighted, abandoned
  solutions are dimmed and folded, a solution started from another solution's node hangs under it, and runs in
  progress show on their solution. A node is labelled with its solution and position (`b2·3`) and its message; the
  node id is in the detail view. "This conversation only" narrows the tree to the nodes the conversation in focus
  wrote. `/api/tree/state` and every group of `/api/tree/scope` carry `requirement` (`id`, `name`, `statement`)
  and `solutions` (the list `node status` prints, with the runs in progress), and a node summary carries
  `solution`, `ordinal`, `label`, `milestone`, `marks`, `auto` and `note` (the words of its newest mark). A tree
  of more than 2000 nodes sends its newest 2000 (it sent the oldest).
  - A big tree opens at once: 0.40 s for 5000 nodes, where reading and checking every node file first took 26.5 s.
    Its summaries come from the commit events until a background reader has checked every node file (`"pending":
    true` on such a summary, `pending_nodes` in the tree's state, then one resync with reason `checked`); a node
    that is opened is always read in full.
  - `view --tree` opens the current requirement's tree, else the workspace-wide tree, else the newest
    requirement's; a workspace with requirement trees only is served, not refused, and the whole-workspace scope
    lists History only when that tree exists (`store=~` without it is refused with the requirements' stores).
    Without `DIR` the default is the bound workspace inside a host, else the nearest workspace from the viewed
    file. The tree routes' refusals speak of requirements and solutions.
  - The version tree's node link names the node's requirement (`/audit?node=<id>@<requirement>`) and selects the
    node in the tree; `window.OSOpticsTree.select` returns `true` or `false` (a node the panel does not show opens
    nothing), and `state()` gains `opened` and `stale`. A closed tree panel no longer re-reads the scope on every
    change; it reads it once when opened. `/api/live/state` `designs` entries carry `name` and `statement`.
  Guide: `docs/en/viewer.md`.
- The Live page follows solutions: its tabs, seats and activity lanes are per solution, and runs that name no
  solution keep the grouping by design case. The scope control offers "Current requirement" and "Whole
  workspace"; "This conversation only" is a button beside it that filters the list, the tree and what AUTO
  shows. The whole-workspace view shows one card per requirement, with its solutions and their state, instead of
  every tab of every requirement, and a "History" card for what was recorded without one; opening a card shows
  that requirement, with "← All requirements" leading back. Runs, nodes and solutions name the conversation that
  made them. For a workbench the protocol is unchanged: `os-optics.select` with `scope: "conversation"` and a
  `design` now shows that requirement with the filter on (without a `design`: the conversation's own runs, as
  before), and the `selection` message echoes `scope: "workspace"` also while a requirement opened from the cards
  is on show. Guides: `docs/en/viewer.md`, `docs/en/viewer-embedding.md`.
- A guide to how work is organised, in English and Chinese: `docs/en/requirements-and-solutions.md` (requirement,
  solution, node, milestone; what the tree panel shows; what happens to existing workspaces; working outside the
  app; parallel work). `docs/en/design-tree.md` documents the new commands, and the skill's design-tree workflow
  says what to do in which order, with the next step for every refusal (`workflows/design-tree.md` 0.2.0 with its
  pages, `tools/node.md` 0.3.0 with its pages, `tools/requirement.md`). The study tools' pages name the `node`
  of a finished study (`sweep` 0.5.0, `sensitivity` 0.5.0, `tolerance` 0.7.0, `zoom` 0.2.0, `optimize` 0.4.0,
  `study` 0.5.0).
- `python -m os_optics_kit.live.auto ARGS`: the Engine's command line for a product's `os-optics` command, with a
  live feed for its ordinary runs. While `OS_OPTICS_KIT_LIVE_AUTO` is set, `project run PROJECT --out-dir DIR` goes
  through the same capture as `os-optics-kit live run`: the run is an attempt from its first second and its progress
  records reach the Live page while it runs (Activity, Rate, the stage), where a host's publication of the finished
  run (`live.adopt`) showed only its result. The caller reads what `os-optics project run` prints: the Engine's
  stdout, its stderr without the progress records, its exit code. Every other command, a `project run` with
  `--progress`, `-o` or an option the module does not know, and a run the feed refuses before it starts are the
  Engine's own, unchanged. A later adoption of such a run finds it published (ALREADY).
- `capture.run_stream(..., notices=STREAM)` sends the wrapper's own lines (`{"live": ...}`, `{"warning": ...}`) to
  another stream than the Engine's stderr.
- Under the same request, `field-points`, `optimize`, `tolerance`, `sensitivity` and `sweep` show on the Live page
  while they run (`live.activity`): the command is an attempt of its Project's version that names the command
  (`activity`), carries the Engine's progress records of the evaluations made in the command's process (at most
  eight a second) and ends without a run. The page lists it as an analysis ("analysis done"), and the case keeps its
  verified result and its current version. Evaluations in worker processes (`--workers` above 1) are not reported.
  The Project is the command's own, or the one its specification names with `project` or `base_project` (as
  `sweep`, `sensitivity` and `tolerance` specifications do; `--base` overrides it), so such a sweep shows as
  running.
- The Live page folds its idle seats away. Every design case has a seat, and a workspace soon holds a dozen: the
  seats column ran past its foot, and the Activity panel left each trace two pixels of height. Both now show the
  most active seats: a seat with a running attempt first, then the seat of the attempt on the stage, then the seats
  by their newest attempt's start or end. The seats column draws eight (fewer where it is too short for their
  slots) and stands for the rest with one line at its foot, "+N idle", which names them in its title and unfolds
  them on a click. The Activity panel draws up to eight lanes, as many as it holds legibly, and notes the rest; a
  burst of records leaves a short afterglow, so a run of one second can be seen. The ticks along a lane's base and
  the rate at its name stay the counted records. Up to four seats, nothing changes.
- The Live page lists the scope's own cases, and the viewer may choose the scope. In a requirement's or a
  conversation's scope the cases of the workspace's other requirements kept their tabs, seats, lanes and command
  rows, tagged as another one's: a workspace with four requirements showed fourteen of them to a conversation that
  owned one. They are now put away (a case the host or the viewer holds as a reference stays listed while it is
  held), and a control in the page's top bar, shown once a host named a conversation or a requirement, chooses what
  the page lists: "Current requirement" (the default with a requirement) or "Whole workspace" (every requirement,
  read-only, as the host's browse-all view), with "This conversation only" as a filter on the list; its title
  counts the cases put away. The viewer's choice lasts until the host names another conversation, requirement or
  scope than it did before. `window.__live` gains `chooseScope(mode)` and `listing()`; `scope()` and the selection
  echoed to the host are unchanged.
- The design tree says why it is empty. A requirement whose assistant ran and analysed but committed no node showed
  "No nodes yet" and nothing else, which read as a broken panel. The empty tree now says what makes a node (a run
  that finishes with a result, or a milestone the assistant saves), and offers "Show the whole workspace", which
  opens the tree on every requirement of the workspace.
- The team record shows who did what. Every `team` journal event records its writer as `actor` when the agent host
  attests it in the command's environment (`DSH_SESSION_ID`, optional `DSH_OSO_ROOT_SESSION_ID`,
  `DSH_OSO_PARENT_SESSION_ID`, `DSH_OSO_PRESET`, `DSH_OSO_AGENT_NAME`, `DSH_OSO_CONTEXT`; OS Optics Agent sets
  them, any host may). `team status` gains `observations.reviews`: per review, who opened and submitted it
  (`started_by`, `reviewer`: session, conversation `root` when attested, preset, context, name), the order of its
  steps, `independent` (true, false, or null when the record lacks the evidence) and the problems
  found (`self-review`, `inherited-context`, `reviewer-changed`, `history-not-read`, `not-staff-reviewer`,
  `other-conversation`, `context-not-fresh`, `reviewer-not-fresh`, `unattested`, `attestation-incomplete`), plus
  `commits_since_start` and `mandate_changes_since_start` (ids in `mandate_changes`: requirements, user changes,
  constraints and criteria recorded or superseded after the review opened); `last_review` keeps its shape. A review
  is independent only when one fresh `os-optics-staff` helper of the opener's conversation, with no other work in
  the record, wrote all its steps: another root conversation, a commander, or the reviewer of an earlier review is
  not; a host that attests the session alone never makes a review independent.
  `team review history` journals the read (a new event type, `review-history`, which older kits skip), and the final
  judgement of a review this kit starts is refused with `HISTORY_NOT_READ` until its writer has read the history.
  `team review start` returns the pending review of the same kind and focus that the same conversation opened
  (`reused: true`) instead of opening a duplicate on a retry. Skill pages `team` 0.2.0 (new subpage
  `tools/team/record.md`) and `design-team` 0.2.0.
  Guide: `docs/en/design-team.md`.
- Inspect inside the Live page: the design tree's row and detail links, the detail's attempt links, the version
  tree's attempt and node links and keyboard A open the audit page (`/audit?node=` or `?stream=`) in an overlay of
  the Live page, a same-origin frame of the Viewer's own origin, with a "Back to Live" control (English and Chinese)
  and Escape. The Live page is never unloaded, so its selection, camera, AUTO, open trees, example, event stream and
  the host's authentication stay as they were; the overlay takes the page's theme and language and follows changes.
  Embedded, the links carry no `target` and never ask for a new window (the workbench frame has no popups);
  standalone they still open a new tab. The overlay frame is sandboxed (scripts, same origin and downloads, so the
  3D view's Save PNG works; no popups, top navigation or forms). Guide: `docs/en/viewer-embedding.md`.
- Embedded in the OS Optics workbench, the Live page opens as an engineering workspace: the design cases' tabs
  (names whole, wrapping to further rows) and the camera, design-tree, Diagnostics and AUTO controls in one toolbar
  drawn to the workbench's metrics; the design cases and the result as docked, collapsible columns beside the bench
  (strips under it in a narrow frame); the design tree docked and left open while the bench is orbited; the
  instrument deck and the strands of light in a Diagnostics drawer, closed until opened; no brand corner and no link
  out; the host's insets kept clear. The first reveal waits briefly for the host's layout as it does for its theme.
  Standalone, the page stays the broadcast (the presentation), which the workbench may also choose. In Dark the
  optical table now stands clearly off the backdrop. Guide: `docs/en/viewer.md`.
- The embedded Live page announces the `layout` capability (and its layout) in its `ready` and takes
  `os-optics.layout {v: 1, layout: "workspace" | "presentation"}` from the authenticated workbench: it sets
  `<html data-os-optics-layout>` and dispatches the window event `os-optics:layout` `{detail: {layout}}`; the classic
  and audit pages ignore it. Guide: `docs/en/viewer-embedding.md`.
- The embedded Live page can show a bundled example design without a model: it announces
  `capabilities: ["examples"]` in its `ready`, and on `os-optics.example.show {case?}` from the authenticated
  workbench (the workbench's "See an example") it shows one of the Kit's catalog-free cases (the default when none is
  named) on its stage, read-only, labelled as an example in English and Chinese, with its traced light and target
  results, in Light and Dark, until "Back to your project", Escape or a selection of the project's own returns to the
  project. The Viewer server computes the example in a private temporary directory it removes at once
  (`/api/examples`); nothing is read from or written to the workspace. Guide: `docs/en/viewer-embedding.md`.
- Embedded, a download the Viewer starts (the 3D view's Save PNG, on the audit page or in the Live page's Inspect
  overlay) goes to the workbench, whose frame has no downloads: every embedded page lists `"download"` in its
  `capabilities`, and after the proof sends `os-optics.download {v: 1, instance_id, filename, mime, data}`, the file
  name made safe (`[A-Za-z0-9._ ()-]`, at most 120 characters, `.png`, `.csv`, `.json` or `.txt`), its type and its
  bytes in base64 (at most 25 MiB). A `blob:` file found, once read, not to be one the workbench takes falls back to
  the page's own download. Standalone pages download directly as before. Guide: `docs/en/viewer-embedding.md`.
- The Live page's `ready` names the example `os-optics.example.show` without a `case` opens:
  `example: {name, title, title_zh}` (the `default` of `/api/examples`), so the workbench describes that example.

### Changed

- A fresh workspace's first `node commit` starts a requirement and its first solution, `s1` (or the name `--branch`
  gives), where earlier kits created a workspace-wide tree with a branch `main`. The requirement is named after the
  Project, becomes the workspace's current one (`.os-optics/current.json`), and the commit says so in its result
  (`requirement_created`). A new tree has no `main` and no `HEAD` until its first node; from then on `HEAD` names an
  existing solution. Nothing that exists is moved or rewritten: a workspace whose workspace-wide tree holds nodes
  keeps using it until a requirement is started (`--requirement none` names it afterwards, and the Viewer shows
  it as "History"); existing requirements keep their branches, `main` and variant names included, and
  read them as solutions; every existing node reads as a milestone. Inside a host, the commit of a binding that
  names no solution still goes to the branch `HEAD` names, else to the tree's only solution, else to `s1`, unless
  that is the solution the host bound another conversation to: then it is refused (`VARIANT_BASELINE_PROTECTED`)
  with the `--branch` to give. The commit of a process bound to a solution never moves an existing `HEAD`. Guides:
  `docs/en/requirements-and-solutions.md`, `docs/en/design-tree.md`.
- Inside a host that binds a conversation to a solution (`DSH_OSO_DESIGN_VARIANT`), `HEAD`, the default reference
  of `node log`, `node show` and `node diff`, and `--parent HEAD` mean that solution's own line: its newest node,
  before its first node the node it starts from, and for a solution that starts from the requirement and has no
  node yet an empty log. They read the tree's `HEAD` before, which under the app stayed on the requirement's first
  solution. Outside a host, and for a host that names no solution, nothing changes.
- What the Kit's skill pages and guides called a "design" in the sense of a container is now a requirement (需求),
  and a branch or a variant is a solution (方案). "Design" stays the word for the optical design in a file or a
  node, and for the design tree. Names in storage and on the wire are unchanged: `designs/`, `design.json`,
  `d-...` ids, `DSH_OSO_DESIGN_*`, the scope values `design`, `conversation` and `workspace`, the record fields
  `design` and `variant`, the option `--branch` (`--solution` is accepted in its place). The briefs that `team
  brief` and `team review start` print follow: they list "the newest node of each solution" where they said
  "Branch heads", and a route names its solution.
- The Live page in the OS Optics workbench shows the requirement of the conversation in focus, not the newest result
  of the workspace. A new conversation that had published nothing saw another conversation's finished case (its targets
  met, its bench) as if it were its own; it now sees "Waiting for this requirement's first visualization" until its
  own first run arrives. `live run` records the publishing conversation (`--session`, by default
  `$OS_OPTICS_KIT_LIVE_SESSION`, then the workbench's `DSH_OSO_ROOT_SESSION_ID` and `DSH_SESSION_ID`) on the attempt,
  the version and a new case, and `live case` and the hub report it; the workbench names its conversation in
  `os-optics.select` (`session`, `lineage`; capability `scope`). Other conversations' cases keep their tabs, marked
  "From another conversation" or "Not linked to a conversation"; holding one shows a "Reference result, not this
  requirement" banner ("not this conversation's" for another conversation's result of the same requirement). A
  conversation that continues another's case makes it its own, the other's versions marked "earlier conversation". An archived case returns for the conversation that published it. A run whose parent is
  another conversation's current version warns `CURRENT_FROM_OTHER_SESSION`. Standalone, and with a workbench that
  names no conversation, the page is unchanged. Guides: `docs/en/viewer.md`, `docs/en/viewer-embedding.md`.
- `live run`, `live case` and `view --live` default to the workspace's own channel, `.os-optics/live`, for a
  Project in a workspace (the nearest folder above it with `.os-optics/current.json`, `.os-optics/VERSION` or
  `.os-optics/designs/`; the OS Optics Agent's workspace has them), instead of a folder in the user's cache. An agent's `live run` in its sandboxed shell (allowed to write only its workspace) failed to publish
  with `LIVE_CHANNEL_UNWRITABLE`, and the Viewer showed the design only after a restart; it now reaches the running
  Viewer, on Windows, macOS and Linux. A run in a workspace also takes its run-directory lock there. The channel
  folder is created private to its owner on macOS and Linux. Outside a workspace nothing changes, and a folder whose
  cache channel was in use before a workspace was created around it (`view --live`, then the first `node commit`)
  keeps it, so a running Viewer and its cases are not split;
  `OS_OPTICS_KIT_LIVE_CHANNEL` and `--channel` still win. What earlier kits published stays in the cache:
  `live case list --project P.json` names it (`earlier_channel`). Guide: `docs/en/viewer.md`.
- The Live page's Light theme now covers its 3D stage: the bench is drawn as ink on paper (a light backdrop and
  floor, grey hardware, glass tinted and outlined, the light in normal blending), each wavelength keeping its hue,
  near-infrared and ultraviolet false colours included, and darkened only as far as it takes to stand at 3:1 against
  the paper; the strands between seats and bench, the vignette, the curtain, the captions and the activity lanes
  follow. Dark stays the broadcast look, with the bench and the blue end of the spectrum lifted to the same 3:1.
  Rays stay on their traced paths in both themes: beams of several wavelengths that travel together are drawn one
  over another with nested stroke widths (longest wavelength widest), so each colour shows without moving a ray.
  A theme switch is in place: the camera, the bench, the selection, a running attempt and the compiled shaders stay.
  Embedded, the Live page stays hidden until the host's first theme arrives (at most a short wait), as the classic
  page does. The command log's timestamps and the panels' units are no longer faded below 4.5:1. Guide:
  `docs/en/viewer-embedding.md`.
- `view --embed` now admits DSH Desktop's exact workbench origin `dsh-app://app` by default, instead of the whole
  `dsh-app:` scheme (the 0.8.0 default). `--parent-origin` accepts the exact form `dsh-app://<host>` (one DNS label;
  no port, path, user or wildcard; `DSH-APP://APP` is canonicalized to lowercase), so sibling origins of the scheme,
  such as the update windows' `dsh-app://shell`, are refused. The scheme source `dsh-app:` is still accepted when
  given explicitly, for launchers that pass it. Guide: `docs/en/viewer-embedding.md`.
- Embedded, the Live page shows no links to other sites (the GitHub and website links of its brand corner): the
  workbench frame cannot open them.
- Embedded, the Live page reads at the sizes the OS Optics workbench gives it (measured in the desktop app: 554 x 742
  beside the chat at a 1280 x 792 window, 298 x 617 at 1024 x 700): the workspace's toolbar wraps its controls
  (AUTO, LIVE) to a further line instead of running past the frame; the tabs' text clears their underline; the
  Diagnostics drawer is at most two rows of instruments (it scrolls) and, in a narrow frame, takes the result strip's
  place, so the stage keeps at least as much height (at 298 x 617: 260 px, was 104). The presentation inside the
  workbench shows no brand corner of its own and reads whole: tab, seat, result and command labels wrap instead of
  being cut, the activity lanes name each case whole (on further lines, the traces under the names), a command
  row's word is never broken across lines, the close-up's caption wraps, under 640 px the seats are a rail with each
  case's name wrapped under its colour and counts and the deck shows the commands and the activity lanes, and under
  400 px those two each take the deck's width (the deck scrolls). Inspect's audit page is one column at 960 px or less: its header and
  figures wrap (no horizontal scroll at 298 px, was 408 px wide) and its 3D view takes the overlay's height (at
  least a 16:9 picture; 554 x 311 at 554 px, was a 38-69 px strip). A geometry preview's notices
  (`GEOMETRY_PREVIEW_ONLY`, `TREE_GEOMETRY_PREVIEW`) read as sentences in English and Chinese, the code kept in the
  tooltip. Guide: `docs/en/viewer-embedding.md`.
- The Viewer carries the OS Optics mark: it is the classic Viewer's header mark and the favicon of the classic page
  and of the Live page. The Live page's brand corner shows the name, as before.
- On the Live page's dark stage a lens reads as glass: its ground edge is a frosted band lit from the key side, so a
  lens has a thickness in three-quarter and side views, and its face rims and barrel outline are quieter. The paper
  (Light) stage is unchanged.
- `workflows/delivery-depth.md` 0.2.0 (kit#216): a criterion the agent proposes is fixed, with its basis, before it
  judges results, and one it revises is reported with its old value, new value and reason; the user is told the
  deliverable, the proposed criteria and the key assumptions as they are recorded; a stretch target or an extra
  format is a next step and never changes what is delivered without the user's word; the delivery names the criteria
  revised and what each review covered.
- `modulator place` and `modulator set-pattern` refuse a `LEVELS` pattern quantized at a wavelength where the device
  model states no phase response (`RESPONSE_NOT_IN_MODEL`, with the model's wavelengths as `available_nm`) and write
  nothing; such a pattern was left to the Engine, which reads the levels through the response at the light's
  wavelength. A model with no phase response at all is still refused by the Engine (`PROJECT_REJECTED`).
  `docs/en/modulator.md` says how a `TABLE` level is chosen (by phase alone; the Engine applies the level's
  `amplitude`, or 1) and to quantize with a table calibrated at the light's wavelength.
- The historical records of four cases say what they are: `data/` of `achromatic-imaging`, `aspheric-lens`,
  `focus-requirement` and `midwave-infrared-imager` keeps an os-optics 0.13.0 run, now with a `record_note`, and the
  case pages say that the case's checks use `project.json` and `expected.json`, not those files.
- `scripts/check_alignment.py` without `--engine` or `--engine-wheel` selects the Engine as CI does
  (`scripts/engine_gate.py`: `engine.candidate_version` when set, else `engine.verified_version`) and stops before
  installing when that version is outside `engine.requirement`. Guide: `docs/engine-alignment.md`.

### Fixed

- `--workers N` (N > 1) in `optimize`, `tolerance` and the study tools works in a sandboxed agent shell on Windows.
  A process with a restricted token may create a named pipe but not open it, so `multiprocessing.Pipe()` failed and
  every run with worker processes ended in `PermissionError: [WinError 5] Access is denied` before its first
  sample; agents fell back to `--workers 1`. The process scheduler now gives such workers a loopback address and a
  one-time token instead: each worker connects back to `127.0.0.1` and the same messages travel over that
  connection. Everywhere else the pipe is used as before.
- The kit's JSON reader (`workflow_common.read_json`: Projects, edit documents, specifications and requests of
  most tools) accepts what Windows PowerShell 5.1 writes: UTF-16 with a byte-order mark (`tool > file.json`) and
  UTF-8 with one (`-Encoding utf8`). Before, `os-optics project example > work/example.json` followed by
  `os-optics-kit edit work/example.json --describe`, the example of `tools/edit.md`, failed on Windows with
  `UnicodeDecodeError`, and a BOM gave `JSONDecodeError: Unexpected UTF-8 BOM`. The Viewer reads its Project the
  same way: `view` on a Project in either encoding ended with `PROJECT_JSON_INVALID` (exit 4), so the desktop app
  showed no Viewer for a project whose `deliverable/project.json` was written that way. `optimize` and `export`
  now read a UTF-16 specification or Project too.
- `render` (and the presentation views drawn through it) keeps the document's own look with an Engine whose
  interactive page follows a light or dark theme: an Optical Simulation View's figure has its dark gradient backdrop
  and the document's beam colours again, instead of the light stage of the capturing browser's theme (a flat
  `#f6f8fa` in headless Chrome), as the Engine's own Save PNG does.
- In a workspace the process may not write (a host's read-only sandbox, a read-only folder or file), a write is
  refused at once with `WRITE_DENIED`, whose message keeps the system's words ("Permission denied", "Read-only file
  system"). It waited 5 s for a lock file it could never open and was refused with `TREE_LOCK_UNAVAILABLE` ("the
  file system does not support file locks"), or with a bare `PermissionError` naming a staging file. The reads
  (`requirement list`, `node status`, `log`, `show`, `diff`, `solution list`, `verify`) answer there without a lock
  or a temporary file, also at once when `current.json` names a requirement that is gone (they waited 5 s);
  `node gc --dry-run` reports without the lock (`"read_only": true`); `node reproduce` without a writable temporary
  directory is refused with `WRITE_DENIED`. A momentary Windows sharing violation on a lock file is still retried.
- On Windows with Python 3.12.4 or later, the folders the Kit makes for its own writes (`node reproduce` without
  `--keep`, a study's node, the Viewer's evaluations and tree previews, STEP export, image simulation, case checks,
  contributions, the live channel's streams) inherit the access of the folder they lie in. Python's `tempfile`
  gave them an owner-only access list, so a process an agent host confines in its workspace-write mode could make
  them but write nothing in them: `node reproduce` was refused with `WRITE_DENIED` there. On POSIX they stay 0700.
  The `reproduce` refusal no longer offers `--keep` as a way out of a read-only sandbox, where no folder is writable.
- In a folder the process may not write, `mode set` and `mode clear` (a bare `PermissionError`), the team lock
  (`TEAM_LOCK_UNAVAILABLE` after 5 s) and a study's `owner.lock` (a bare `PermissionError` after 5 s) are refused
  at once with `WRITE_DENIED`; the live channel's locks give up at once (the run goes on without them).
  Inside an OS Optics host (`DSH_OSO_ROOT_SESSION_ID` or `DSH_OSO_DESIGN_ID` set), whose sandbox does not let a
  shell write the user settings file unless the person chose Full access, the `mode set` / `mode clear` refusal
  names the settings file and says the person changes Design mode (设计模式) in the workbench header, instead of "a
  read-only sandbox" (its `control` gives the labels in English and Chinese), or, while the host's
  `OS_OPTICS_DESIGN_MODE` decides the mode, that the override decides; the `mode` reference sends the agent there
  instead of `mode set`, and the design-tree refusal table's `WRITE_DENIED` row states its conditions first.
  `mode set MODE` with MODE already saved writes nothing (no refusal where the file may not be written).
- A fresh user's figure commands inside an agent host's sandbox (matplotlib's own folder missing and not
  creatable) print no "created a temporary cache directory" warning or `PermissionError` traceback at exit any
  more, and do not build the font cache anew on every run: before each command, when `MPLCONFIGDIR` is unset and
  matplotlib's default folder neither holds this matplotlib's font cache (then it is only read) nor can be written,
  the Kit sets it to `<workspace>/.os-optics/cache/matplotlib` in a bound workspace (made only then), else to one
  stable folder in the temporary folder.
- On POSIX, `_tempdir.TemporaryDirectory` is `tempfile.TemporaryDirectory` itself again: a subfolder made read-only
  inside it is removed at the end, as before.
- `mode set` and `mode clear` (kit#213): a refusal outside a host names the settings file, not the staging file
  next to it (`.settings.json.<pid>-<hex>.tmp`); `mode set autonomous` with nothing saved writes nothing and says
  so in `note` (autonomous already applies; in a host it was refused and sent the person to the workbench header);
  under `OS_OPTICS_DESIGN_MODE`, where set and clear still save, `note` says the saved mode (or the default) applies
  once the override is unset; on Windows a file where a folder of the settings path goes is `SETTINGS_UNREADABLE`,
  not a bare `FileExistsError`. Only the commands that may import matplotlib (`plot`, `measurements`, `sfr`, `mtf`,
  `image`, `present`, `sensitivity`, `tolerance`, `optimize`, `study`) choose its folder, so the others no longer
  make `<workspace>/.os-optics/cache/matplotlib`.
- The commands that write results, figures or Projects (`measurements`, `plot`, `sfr`, `mtf`, `image`, `present`,
  `render`, `field`, `field-points`, `report`, `sensitivity`, `tolerance`, `sweep`, `optimize`, `zoom`, `study`,
  `compare`, `candidates`, `edit`, `export`, `import-prescription`, `modulator`, `cad`, `dfx`) refuse an output
  folder they may not write with `WRITE_DENIED` ("reading works as usual"), as the tree commands do, instead of a
  bare `PermissionError` (`render`: `FILE_ERROR`; `field`: a traceback) (kit#212). A `PermissionError` on a path
  the process cannot read, such as a folder given as an input file on Windows, is not called a refused write.
- The embedded Viewer no longer prints `UnicodeDecodeError` tracebacks into its log at every start on Windows when
  the workspace's path holds characters outside ASCII (a Chinese folder name): `icacls`, which protects
  `.os-optics/run`, echoes the path in the console's code page (GBK), and its answer was read as UTF-8 text in
  Python's UTF-8 mode, the app's runtime. It is read as bytes now, and a refusal keeps icacls's words.

## 0.8.0

Kit requires `os-optics>=0.17,<0.18`, verified with os-optics 0.17.0 and catalog release 2026-10-28.1. A Kit release
supports one Engine minor: use os-optics-kit 0.7.0 with os-optics 0.16. os-optics 0.17.0 leaves every Engine input
hash unchanged and adds the prescription writer that `export zmx` and `export manufacturing` use. This release brings
the design-team architecture (`os-optics-kit team`), the user's design mode (`os-optics-kit mode`: Autonomous, the
default, or User-Directed), unattended guidance for Autonomous mode, the design tree (`os-optics-kit node`,
`view --tree`), the embedded Viewer and the Live page themes.

### Added

- Autonomous design mode runs unattended: nobody is expected to answer, and the user may step in at any time.
  `os-optics-kit mode` reports `interaction` (`unattended` or `interactive`) and its autonomous guidance says to
  settle ordinary ambiguity, record assumptions, adapt to missing tools or helpers, never wait for approval or a
  reply, and treat difficulty or a missed target as no reason to stop, while keeping the user's instructions,
  requirements and authorisation boundaries. Every helper brief (`team brief`, `team review start`) includes a
  "Working unattended" section in both modes; the lead's brief has one in autonomous mode. `tools/mode.md` gains a
  "Working unattended" section and the skill's first step reads the mode. Guide:
  `docs/en/design-team.md#working-unattended-autonomous`.

- `os-optics-kit mode` and the skill page `tools/mode.md`: the user's design mode, one setting for every agent
  host. Autonomous (自主设计, the default) leads the design and adopts the design team on its own when the work is
  long or hard; User-Directed (用户主导) follows the user and starts no team record, helpers or reviews on its own,
  with every tool still available. `mode set|clear` writes `design_mode` to `~/.os-optics/settings.json`
  (`$OS_OPTICS_USER_SETTINGS`); `OS_OPTICS_DESIGN_MODE` overrides it for a session. The skill's first step reads
  it, `workflows/design-team.md` says when to adopt the team per mode, and `team status` reports `design_mode`.
  Guide: `docs/en/design-team.md#design-mode`.
- `os-optics-kit team` and the skill pages `workflows/design-team.md`, `workflows/optical-review.md` (with an
  optional methods menu), `workflows/mission-review.md`, `guides/knowledge.md` and `tools/team.md`
  (os-optics-agent#12): any agent host can run a long design as a resident lead with temporary staff, tactical
  commanders and secretaries. `.os-optics/team/` keeps an append-only record beside the design tree: the user's
  requirement verbatim (never rewritten), a ledger that keeps user changes and external constraints (with their
  source) apart from the team's assumptions, criteria and strategies (versioned) and from facts (with evidence),
  views and methods (with conditions, evidence strength and counterexamples), metric layers (final, proxy,
  diagnostic), routes (a stopped route is not reported as infeasible), delegated tasks with mandates, handoff notes
  and instance starts and ends, five host-neutral role cards, kit-written briefs for fresh helpers, two-stage
  independent optical and mission reviews (the first stage withholds the team's criteria, views and rankings;
  `review history` is refused before the first judgement) and observations for the lead (`team status`, no
  thresholds). Private skills at task, project (`.os-optics/skills`) and user (`$OS_OPTICS_USER_SKILLS`, default
  `~/.os-optics/skills`) scope carry provenance, never overwrite, never shadow `optical-design` and are never
  published. Guide: `docs/en/design-team.md`.

### Changed

- Live page in a narrow window: at 900 px wide or less, where the language button and the appearance control used
  to be hidden, a gear button (Settings) now opens a small menu with Appearance (System, Light, Dark) and Language
  (English, 简体中文). It sets the same stored choices as the full controls and the classic page, in place (no reload;
  the camera, the case on air, the selected design-tree node and open panels stay), works from the keyboard (arrow
  keys, Home/End, Escape returns focus to the button) and is labelled in both languages. In a window 560 px wide or
  less the top bar's right-hand controls move to a strip of their own under it, so the case tabs, the design-tree
  button and the on-air mark all stay on screen. Wider windows keep the full controls; embedded, the workbench still
  decides and neither form is shown. The menu's script is the new `/assets/live-settings.js`.

### Fixed

- Guidance no longer makes an autonomous design wait for a human: `workflows/mission-review.md` asks the user about
  an unclear goal only in user-directed mode (autonomous records the most reasonable reading as an assumption and
  keeps a route for another), and `workflows/design-team/hosts.md` no longer suggests asking the user to start a
  helper session. A regression test scans every skill page, role card and the autonomous guidance for phrases that
  wait for the user; the only asks left are for user-directed mode and publishing under the user's GitHub account.
- Embedded Viewer bridge: it sends one `/api/embed/config` request at a time. The once-a-second instance poll and the
  messages to the parent share the request in flight instead of adding a new one every second while a slow server
  (a busy machine) has not answered, and a request that has not answered in 10 s fails and ends the authentication
  until the parent's next challenge. A message to the parent is still sent only after a config request started
  after it was queued names the authenticated instance; the startup load shares the same request and timeout.
- Embedded Viewer (`view --live --embed`): pages and redirects now send `Cross-Origin-Resource-Policy: cross-origin`
  (JSON routes and assets keep `same-origin`). The workbench checks that the Viewer is alive with a credential-less
  `no-cors` fetch of its URL from the workbench origin, which `same-origin` made Chromium refuse, so the real Viewer
  stayed "disconnected" in the packaged workbench. Who may frame the page is still decided by `frame-ancestors`.
- Viewer server: the listen backlog is now 128 instead of socketserver's 5. The Live page opens about a dozen asset
  requests at once, and Windows refuses connections when the backlog is full, so the Live page in a packaged workbench
  sometimes never started.
- Live page in Chinese: the design-tree inspector's render source ("computed run", "archived evidence", "Project
  geometry preview (not a computed result)") is now translated instead of staying in English.

### Added

- Live page themes (#145): the Live console has System, Light and Dark appearances like the classic page. Standalone,
  a compact control beside the language button sets the same stored choice as the classic page's Appearance control
  (`os-optics.viewer.theme`), so it holds after a reload and on the linked audit page; embedded, the workbench's
  `os-optics.theme` decides and is never stored. Light keeps the 3D stage dark (its light is drawn additively) and
  turns the tab bar, seats, results, deck, design and version trees, popovers, controls and the activity, rate and
  spot canvases light, with readable text; dark is unchanged. The colours are CSS custom properties, which the
  canvases read through the new `/assets/live-theme.js`; `data-theme-fixed` is retired. Optical results are unchanged.

- Viewer appearance and language (v1.0 UX): the classic page gains a Dark theme and an Appearance control (System,
  Light, Dark), kept in `localStorage` and applied before first paint by the new `/assets/prefs.js` (no flash of the
  wrong theme). The Live page speaks Simplified Chinese as well as English (`/assets/live-i18n.js`: the deck, seats,
  results, version tree, Earlier picker, design tree, statuses and engine phases), switches language in place with a
  standalone 中文/EN button, and keeps its dark stage. The embed bridge gains `os-optics.locale` (`"en"` or
  `"zh-CN"`), and `os-optics.theme` now takes effect on both pages; host values are applied, never stored, and hide
  the page's own controls. Both pages honour `prefers-reduced-motion` (the Live camera starts fixed wide) and show
  a visible keyboard focus ring; the Live page shows a plain message when WebGL is unavailable instead of failing,
  marks a lost connection on its LIVE badge, and uses CJK-capable font stacks. Optical results are unchanged.

- `os-optics-kit node layout docked|floating|minimized [--reason TEXT]` and `tree.layout` (#138): a `ui.layout`
  event in the design-tree journal, a presentation hint for a workbench showing the conversation (no ref changes;
  readers may ignore it). The published event schema documents it.
- `optimize ... --commit-best [--branch B] [-m MSG] [--workspace DIR]` (#138): reruns `best-project.json` into
  `DIR/best-run/` and commits it to the design tree with `result.json` archived as `optimize-result`; stdout adds
  `commit` (node id, branch, seq, or the refusal) without changing the optimization's status or exit.
- Skill pages (#138): `guides/context-budget.md` (never print bulk files, one-line script output, studies instead of
  loops, edit by ID, rerun before quoting) and `workflows/design-tree.md` (when to commit, artifacts before the
  commit, citing node ids, branches, rollback, `--commit-best`, layout hints); `tools/optimize.md` 0.3.0,
  `tools/node.md` 0.2.0 and the SKILL.md routing table.
- `os-optics-kit view --tree [DIR]` (#143, design-tree source): the #137 design tree of a workspace in both viewer
  pages. In the `--live` command center a TREE button opens every node reachable from a branch, with branch and HEAD
  badges, scores and messages; selecting a node shows how it renders and links `/audit?node=<id>`, the classic page
  pinned to that node. A node renders from the first source that holds: the run of an ended live attempt linked to
  it (bound to it, its manifest the archived one, its Project the node's), then the node's archived
  `viewer_scene_json` / `viewer_snapshot_json` artifacts (size-, hash- and Project-checked, gzip allowed, reads and
  decompression bounded), then a labelled geometry preview (`TREE_GEOMETRY_PREVIEW`); `tree.render.tried` says why
  the earlier sources did not hold. Read-only GET/HEAD endpoints under `/api/tree/` (`state`, `refs`, paged `nodes`,
  `node/<id>` with its `snapshot`, `scene`, `events`, and `artifact/<sha256>`; `nodes` pages by `after_seq`, and by
  `offset` among nodes no commit added); selecting history never writes the store or moves a ref. New journal events
  reach the page as `tree` events on `/api/events` within the poll interval, chained by `from_seq` / `tree_seq`, with
  a `resync` on rotation, a seq gap, a ref or HEAD move that makes earlier nodes reachable again (`refs`), or reset;
  `/api/live/state` carries the tree state, and a live attempt names its `node_id` when its records do (its ◆ link is
  drawn only with `--tree`; without it `/audit?node=` and `/api/tree/` are `404 TREE_NOT_ENABLED`). Node fields are
  checked before any store path is built from them (`TREE_OBJECT_CORRUPT`, 422), only regular files are read, and the
  poller only drops views that no longer hold (a preview or archive becomes the run once a linked attempt ends).
  Guide: `docs/en/viewer.md`.
- `os-optics-kit view --embed` (#143, B1 hosting and bridge) serves the viewer for an OS Optics workbench iframe. It binds an explicit IPv4 socket at
  `127.0.0.1` (port 0 unless `--port`), publishes `http://127.0.0.1:<port>/`, answers only that `Host` and never
  opens a browser; any other `--host`, a failed IPv4 loopback bind or an endpoint that cannot be kept private exits 4
  (`EMBED_HOST_INCOMPATIBLE`, `EMBED_BIND_FAILED`, `EMBED_ENDPOINT_UNPROTECTED`) before anything is published, and a
  failed start removes a descriptor whose viewer is dead. Responses send `frame-ancestors 'self'` plus the instance's
  approved parent origins and no `X-Frame-Options`: the default is only `dsh-app:`, a Web workbench passes its exact
  origin with `--parent-origin` (`http://127.0.0.1:<port>`, ports in canonical decimal; an explicit `:*` port is
  accepted but admits every loopback page of that host, another OS user's server included, and prints a JSON warning
  on stderr), no other
  scheme source is accepted and IPv6-literal parents are refused, since Chromium rejects them; ordinary `view` keeps
  its frame policy. Once ready it atomically publishes an owner-only endpoint descriptor (`--endpoint-file`, default
  `.os-optics/run/viewer.json` in the workspace of `--tree` when given, else of PATH, Git-ignored) with the URL, PID, public `instance_id`, Kit
  version, workspace, served design tree (`tree_root`, null without `--tree`), channel, resolved input, embed state, start time and a separate 32-byte per-instance
  secret, and removes it on a clean stop. POSIX checks every ancestor directory and writes relative to the checked
  directory; Windows reads the DACL back and refuses one that is not private to the user. A group-writable ancestor is accepted only for its owner's
  private, primary group. `--ensure` reuses a running viewer of the same workspace, design tree and input after an HMAC health check (redirects are never followed; the answer holds no
  workspace path or pid), else starts one with a new identity; a start that replaces a live instance's descriptor names
  it in the startup record's `embed.replaced` (`{pid, instance_id}`). The page bridge (`embed-bridge.js`) answers
  `os-optics.auth.challenge` from its parent window with an HMAC-SHA-256 proof computed by the server, so the secret
  never reaches the page, and accepts `os-optics.select`, `insets` and `theme` (and sends `ready` and `selection`,
  each after re-checking that the server is still the authenticated instance) only after that, to and from the
  parent's exact origin; an opaque `"null"` parent is refused. Reference verifier:
  `os_optics_kit.viewer.embed_auth.verify_descriptor_proof`; guide `docs/en/viewer-embedding.md`, including the DSH
  Desktop requirement to register `dsh-app` as a standard, secure scheme.
- `os-optics-kit node` and the Python API `os_optics_kit.tree` (#137): a design tree in the workspace, under
  `.os-optics/`. `node commit P.json --branch B [--run RUN | --metrics M.json] [--artifact ROLE=FILE]` records a
  node: the Project (stored by its Engine hash), its parents, the RFC 6901 pointers of what changed, the metrics of a
  current run with their provenance and archived evidence (a stale run is refused, `METRICS_STALE`), the Engine and
  catalog pins and caller-supplied artifacts; the node ID is the hash of that identity, so repeating a commit returns
  the same node. A FILE modulator pattern beside the Project is archived and restored beside the checked-out Project
  (`RESOURCE_MISSING`, `RESOURCE_UNSUPPORTED`). `node log`, `show`, `diff` (metrics comparable only for the same
  Engine build and catalog), `checkout` (verifies the object and evidence; no run directory needed), `ref` (with a
  compare-and-swap, `REF_CHANGED`), `gc` (with a grace period) and `schema`. Objects, nodes and artifacts are
  published without overwriting; refs change under a short workspace lock with an intent record, and a numbered event
  journal (`events.jsonl`, rotated at 8 MiB) is recovered after an interruption. The JSON Schemas and a CLI-generated
  fixture (three branches, 20 nodes) are published in `docs/design-tree/`
  (`python scripts/design_tree_fixture.py --write|--check`); guide `docs/en/design-tree.md`.
- `export manufacturing P.json --out DIR [--configuration ID] [--spec SPEC.json] [--requirements REQ.json]` (#134)
  writes the lens manufacturing table of a coaxial Project as `manufacturing.json`, `.csv` and `.md`, with
  `loss-log.json`. One row per glass element joins the Engine's surface table (radii, conics, aspheres, centre
  thickness, clear and mechanical diameters, glass with catalog provenance, n_d and V_d, as its exact decimal texts)
  with the kit's lens part (edge thickness, sags) and the values of the `cad export` spec and the `dfx check`
  requirements. Each field is `{value, unit, iso10110, source}`; a field no input states is null and a
  `SPEC_FIELD_MISSING` loss-log entry. n_d and V_d are written only when the glass's declared validity band (vacuum
  wavelengths) holds the d line and the d, F and C lines respectively; a value extrapolated beyond the band is left out,
  and a constant-index glass has no V_d. A system the surface table refuses, or a lens the kit cannot build, writes only
  the loss log and exits 1. It needs an Engine with `os_optics.prescription.extract_surface_table`.
- `os-optics-kit export tolerance-report` (#134) writes a tolerance budget from saved studies, with the `export zmx`
  loss log. It reads a tolerance study and, optionally, a sensitivity study of the same base Project, and needs no
  Engine. Per target it gives the tolerance, sensitivity, contribution `|S x T|`, RSS total and shares, margin and
  inverse tolerance. It also gives the Monte Carlo yield with a Wilson 95 % interval, as built and compensated, and
  the compensators. Every parameter is bound to an element, surface and field, or listed `PARAM_UNBOUND`. What the
  study did not simulate is listed as `TOLERANCE_NOT_SIMULATED`: surface form, homogeneity, index and Abbe grades,
  and unperturbed element fields. Only an exact nominal target value gives a margin and inverse tolerance; another
  kind is named (`nominal_value_kind`, `NOMINAL_NOT_EXACT`). Exit 1 when an entry is `REFUSED` (the files are still
  written), 4 for invalid input, including yield counts outside 0 <= numerator <= denominator.
- `tolerance` and `sensitivity` parameters (and compensators) take an optional
  `"binds": {"element", "surface", "field"}`. It is validated (`SPEC_INVALID`) and carried into `study.json` and the
  parameters of `summary.json`; a spec without it writes the same outputs as before.

### Fixed

- The lens-starting-point worked example and its smoke (`scripts/lens_workflow_smoke.py`, the Development mains
  job) named os-optics-lens records by source-encoded ids such as `retrofocus-35-f1`, which os-optics-lens `main`
  retired without aliases; they now use its neutral ids (the same designs, e.g. `lens-42d6d39d6c43`), its
  `--provenance` fields and the per-record notices in its `licenses/attributions.json` license file (skill 0.1.1).
- The interop cases' requirement files (`interop-diffraction`, `interop-metasurface`, `interop-optimization`,
  `interop-quantum`) asked for `os-optics>=0.16,<0.17` together with `os-optics-kit>=0.6,<0.7`, which no install
  satisfies (Kit 0.6 requires os-optics 0.15); they now ask for `os-optics-kit>=0.7,<0.8`. The guides name the
  0.7.0 ranges (`os-optics>=0.16,<0.17`); the quoted results keep the os-optics version they were computed with.

## 0.7.0

Kit requires `os-optics>=0.16,<0.17`, verified with os-optics 0.16.0 and catalog release 2026-10-28.1. A Kit release
supports one Engine minor: use os-optics-kit 0.6.0 with os-optics 0.15. os-optics 0.16.0 leaves every Engine input
hash unchanged; its untraced-light probes stop at the default budget unless a power requirement reads them, so a
target that only a raised `compute_budget` decided may now read `UNKNOWN` (`MAX_PATHS`).

- `sweep`, `sensitivity`, `tolerance`, `study candidates` and `study run` take `--evaluator run_project|session` and
  `--keep-runs none|failed|best|all` (#133). `session` evaluates every sample with one Engine `EvaluationSession` per
  worker process and asks it only for `requirements` and `solid_check` (and `surface_exposures` for a design with a
  power rating); a target reported `CAPABILITY_NOT_COMPUTED` extends the evaluation with `plane_bounds`, then
  `complete`. No run directory is written. The record is built through the same summary as a run's, so outcomes,
  statuses, target values, assessments, warnings and the project, input and Engine-build hashes equal
  `run_project`'s (checked with exact equality for every requirement-based case study spec by
  `scripts/check_session_parity.py`); its `result_hash` is the selective result's, and `evaluation.not_computed`
  lists what was skipped. A design with invalid optical solids gets the `run_project` refusal record. The mode is
  part of the study identity, so a resume refuses to mix evaluators (`STUDY_IDENTITY_CHANGED`, `saved_evaluator`);
  a `run_project` study's files are unchanged. `--keep-runs` makes complete runs for chosen samples of a session
  study after it ran, verifies them as `os-optics project verify` does and compares them with the record
  (`kept_run`); a resume checks them again. Compensated tolerance studies run their solves with the session too
  (`study.compensation:run_compensated_session`). With os-optics 0.15.0, on the 12-sample beam-expander sweep
  (`--workers 1`, a shared 16-CPU Linux server), the median sample took 0.108 s instead of 0.255 s and the execution
  1.42 s instead of 3.14 s. `budgets_exhausted` depends on the evaluator: a session record omits a budget that only
  a capability in `evaluation.not_computed` exhausted (the untraced-light probes, say); the parity script compares
  exhausted budgets on the records without those. The default evaluator is unchanged.
- `optimize` spec `solver.lagged: {"sources": [kinds], "refresh_every": N}` (opt-in) lags the Jacobian rows of
  costly sources (#132). At a lagged Jacobian the probes leave out the listed source kinds
  (`Adapter.evaluate(x, skip=...)`, which states what it did not compute) and those rows are copied from the last
  full Jacobian: the first one, then every N-th. The start, steps and the solver's last point are evaluated in full;
  `best`, `closest`, `feasible_count` and `infeasible_reasons` come from full evaluations only; a convergence on a
  lagged Jacobian continues from that point on a full one, so `CONVERGED` never rests on lagged rows. Lagged history
  lines carry `lagged: [kinds]`; `result.json` adds `counts.lagged` and `termination.last_jacobian_lagged`. Refused
  before any evaluation: a kind nothing reads, under `slsqp` a kind an objective reads, under `trf` every row lagged,
  a missing `refresh_every`. Without the option the outputs are unchanged. The optimize guide documents forward
  differences as the first lever, the lag's trade-off and why skipping a source is not offered.
- `optimize --workers N` (`solver.workers`, `optimize.run(..., workers=N)`) evaluates the finite-difference probes
  of each Jacobian on warm worker processes (#131). Each of the min(N, 2 x variables) spawned workers builds the
  problem and its engine session once from the run's `spec.json`; probe i always runs on worker i mod N; the start,
  the steps and the verification stay in the calling process. The probes are recorded in probe order with a serial
  run's indices, and repeats, cache hits and the budget are settled as before, so `history.jsonl` and `result.json`
  are the same for every N except each evaluation's `seconds` and the timing counts; N is not written to
  `spec.json` or `settings`. `result.json` `counts` adds `workers`, `parallel_seconds` and `pool` (null with one
  worker; else its size, start-up, per-worker start-up, build and first-evaluation seconds, the probe batches,
  fallbacks and respawns). N above the logical CPUs is `BUDGET_INVALID`; a worker that dies is replaced and its
  probe evaluated in the calling process; a worker that sees another problem stops the run
  (`PROBE_POOL_MISMATCH`); Ctrl-C ends the run `INTERRUPTED` (exit 130) with no worker left. With one worker the
  outputs are unchanged apart from the three new count keys.
- `edit` change records and `compare` input differences open lists (#136). One structural diff
  (`os_optics_kit.project_diff`) serves both: list elements are matched by their `*_id` member when they carry one
  (`surface_id`, `member_id`, ...) and by index otherwise, so a one-radius edit is one field,
  `{"path": "model.surfaces[S2].radius_mm", "pointer": "/model/surfaces/1/radius_mm", "before", "after"}`, instead
  of both whole surface lists, and `compare` lists `model:AS-L1.model.surfaces[S2].radius_mm` with both values
  instead of a hash of the list. The pointer (RFC 6901, relative to the object) keeps the index, as
  `set_optical_model_value` takes it. A list element added, removed or reordered is one field with `change`
  (`added`, `removed`, `moved`); in `compare` an element only some runs have is one input, and a reorder of
  elements matched by id is one input keyed by the list (`model:AS.model.members`) with its ids in each run's
  order. Only a list of numbers longer than 200 JSON characters (tabulated data) is still compared as a hash.
  Dict-only paths are unchanged; a path into a list now names the element (`nominal_pose.position_mm[0]` instead of
  `nominal_pose.position_mm`), and the record states `schema_version` 2. `sensitivity`, `tolerance` and
  `optimize` read the base value of a `set_optical_model_value` member from this diff instead of a separate
  lookup; a parameter unit other than the member's unit is now converted exactly instead of through the probe line
  (31382.5470238 um, not 31382.547023799998), and a field whose base value equals a probe value is found as well.
- The Kit's files are written by one atomic writer (#135). `edit`, `dfx`, `cad export`, `present`, `plot`, `zoom`,
  `modulator place` and the other tools used a writer whose temporary file had one name per process and whose move
  into place was tried once: threads writing the same file collided (830 of 1,600 writes failed in a test of 8
  threads), on Windows a file open for a moment in a viewer, scanner or editor refused the write
  (`PermissionError` [WinError 5]), and a failed write left `.NAME.tmp-PID` behind. They now share the study store's
  writer: a unique temporary name per write, the move retried for about 1 s while Windows refuses it, and the
  temporary file removed whenever the write fails.
- `os-optics-kit view PATH --live` broadcasts optical work in progress (#116, first prototype): one featured 3D bench
  with an automatic camera and stream director, schematic light before a run's traced rays exist, data flows during
  the Engine's computation and a reveal of the traced rays, spot and targets when the run lands, and a browser-style
  tab per design case (click to hold, AUTO to resume). The audit page stays at `/audit` (`/audit?stream=CASE/N` for
  attempt N, key `A`). `os-optics-kit live run P.json --out-dir RUN` is `os-optics project run --progress json` with
  the progress records copied to a live channel outside the run directory; its output, run directory and exit code
  are the Engine's; `--agent` (or `OS_OPTICS_KIT_LIVE_AGENT`) names the agent that runs it.
  The page shows a seat per design case with its agents on the left, the featured bench in the centre with close-ups
  and returns to a wide operations shot, results with the run's own spot diagrams and its parent versions' results on
  the right, and a lower instrument deck (recent
  commands, an activity lane per seat, the interaction rate in events per second: dispatches, Engine progress records
  and run ends, with commands counted apart). Command bolts, progress streams and a result handoff flow
  between them. An upper-left brand corner links to opensci-optics.com and GitHub (in a new tab); in a close-up it fades
  to one line with the website link at the left end of the tab row. `D` (or DIRECT) switches the camera between
  directed shots and a fixed wide view (`?camera=wide`); scenes load in a worker and are built in slices, so switching
  streams does not stall the page.
  A tab is one design case, not one Project file: `live run --case ID` (with `--case-title`, `--label`) keeps a
  design's tab and seat across new file names, and each run registers a version of it in the channel
  (`designs/<case>/`: versions with their parent, attempts, the current version). Content equal to a version is a
  retry of it; the parent is `--parent VERSION`, `--parent-project FILE` or `--root`, else the `edit` record beside
  the Project, else the current version, never a file name or time; `--keep-current` leaves the current version.
  An edit's base that is not a version yet is registered first from the record's base file (`registered_as`
  `base`, warning `BASE_REGISTERED`, `parent_basis` `unknown` where its own ancestry is not available).
  Before the run, `live run` refuses an unknown parent, a conflicting `--version`, an edit base it cannot verify and
  a run directory another live run is writing (`PARENT_NOT_FOUND`, `VERSION_CONFLICT`, `BASE_NOT_REGISTERED`,
  `RUN_DIR_BUSY`, exit 4) and writes its case, version and attempt on stderr (`{"live": ...}`). It gives the Engine
  a private copy of the registered bytes in the Project's folder (`.NAME.live-*.json`, removed after the run), and
  a result is shown only for the version whose content it computed: without the copy `live run` warns
  `LIVE_INPUT_UNPINNED`, and a run of other content warns `LIVE_INPUT_CHANGED` and has no result (`other-input`,
  "other input" on the page).
  `live case list|show|current` reads the version trees and sets the current version. Each tab opens a version tree
  (keyboard reachable) for inspecting any version or attempt without changing the current version; parallel branches
  and retries of one case are followed at once, a quiet long run stays running on its heartbeat and a run whose
  `live run` is gone becomes lost. A design case with no activity in the 12 hours before the viewer started is
  archived: no tab or seat and never on air by AUTO until a new attempt starts, but **Earlier N** after the tabs
  opens its version tree (`live case list` marks it `archived`). `OS_OPTICS_KIT_LIVE_CHANNEL` sets the channel of
  `live run`, `live case` and `view --live`; channels of earlier kits (`streams/`) are shown read-only, and
  `--stream-id`, `--project-name` remain aliases.
  `os-optics-kit live demo` runs five lens cases of the kit at once by seats A1-A3, one design case each (the Sonnar
  as three wavelength branches of one case, the MWIR imager, the aspheric lens, a focus sweep with one branch back
  and a zoom series with one retry) and opens the broadcast. Without `--live` and `live`, nothing runs differently.
  Guide: `docs/en/viewer.md` ("Live broadcast"); skill pages `tools/live.md` and `tools/view.md`.
- `os-optics-kit dfx` screens a Project for manufacture, assembly and test (DFM, DFA, DFT) against a capability
  profile (#81). It is opt-in and read-only: nothing else in the kit runs it. `dfx check SOURCE` (a Project, a saved
  run with `--project`, or an assembly plan directory) selects any combination of families with `--family`, rules
  with `--rule`/`--skip`, lenses with `--lens`, and takes requested tolerances from `--requirements` (schema
  `os-optics-kit.dfx-requirements`) or a `cad export` `--spec`; fringe and ISO 10110 texts are carried, never
  interpreted. DFM measures thicknesses, aspect ratio, aperture margins, and per surface over its clear and machined
  domains slope, concave local radius, vertex radius ratio, departure from the vertex-and-rim sphere, departure slope
  and inflections (planes, spheres, conics, even aspheres). These facts and the glass thicknesses are certified by
  outward-rounded interval branch and bound: EXACT when the bound meets the attained value, else BOUNDED, and a
  bounded value decides a limit only when the whole interval does. DFA counts the Engine's optical-solid findings and an assembly plan's recorded findings by category,
  and every plan finding of Engine severity ERROR (`DFA.PLAN_ERRORS`, HARD). DFT counts the form test methods whose
  envelope reaches each surface in one real setup (for example one transmission sphere and its R-number band), with
  departure limits compared under the reference sphere their source states, and the ratio T/(2U) against a qualified
  expanded uncertainty bound to the surfaces it applies to (`applies_to`, `subjects`). A limit is compared only with a
  request of the same definition (slope-error window, irregularity or total form PV, clear-aperture domain, round
  element); otherwise the row is NOT_EVALUATED. Each row states its
  outcome (PASS, ADVISORY, MANUAL_REVIEW, FAIL, NOT_EVALUATED with a reason, NOT_APPLICABLE), the limit row and its
  sources; nothing missing is PASS. `dfx.json`, `dfx.md` and `dfx.csv` are written and the command exits 0 unless
  `--fail-on` trips. The bundled profile `public-screening` holds published typical capabilities and stated
  assumptions, not supplier approved and with no expanded uncertainty; `dfx profile export|import|validate|show`
  and `--overlay` (`USER_DEFINED`, `SUPPLIER_STATED`) let you edit the limits as CSV tables. `dfx metrics` and
  `dfx rules list|show|validate` describe the catalog. The skill page is `tools/dfx.md` (profile editing:
  `tools/dfx/profile.md`); the guide is `docs/en/dfx.md` and `docs/zh-CN/dfx.md`, with a worked example under
  `docs/examples/dfx/`.
- `os-optics-kit cad export PROJECT --lens ID ... --out DIR [--spec SPEC.json]` exports custom lens elements for
  quotation and production (#114). Each selected glass element (`L1`, `UNIT/L4`, `D1:G2` for one glass of a cemented
  group; a unit or cemented lens id selects all of its glasses) gets its own millimetre STEP solid and one dimensioned,
  toleranced ISO 10110 drawing as PDF and editable DXF, named by part number, plus `export.json`. The solid holds
  planes, spheres, circular cylinders, pure conics and axicons exactly and an asphere as a B-spline within
  `--max-deviation` (default 0.0001 mm, stated per surface); it is read back and checked against the Project
  (validity, centre thickness, outline, volume, surfaces) before it is written. The drawing shows the cross-section,
  outline, clear apertures, centre and edge thickness, radius and chamfer callouts, the ISO 10110 table, asphere
  tables and a title block; the DXF holds the part at true size with real DIMENSION entities and their tolerances.
  Every dimension the Project states prints its exact value, never rounded, so the printed limits of a toleranced
  dimension hold the solid's nominal (`drawing.callouts` give the exact `nominal` and `limits_mm`). A DXF dimension's
  text is written out at the PDF's place, and table cells never break a number. A sheet that cannot be laid out
  legibly is `DRAWING_DOES_NOT_FIT` with no files, and its `details.layout` says what does not fit.
  Tolerances, ISO codes, coatings, chamfers and part numbers come only from the spec file (schema
  `os-optics-kit.lens-spec`): a part that lacks a required value is a `QUOTATION_DRAFT` whose drawing is marked and
  lists the missing fields, and an element whose geometry cannot be exported (thin lens, Zernike, XY, biconic or
  toroidal surface, shaped clear aperture, GRIN or birefringent glass, ...) is `UNSUPPORTED` against its id with no
  files. `ezdxf` is a new dependency of the Kit. The skill page is `tools/cad/export.md`; the guide's new section is
  "Export lens parts" in `docs/en/cad.md` and `docs/zh-CN/cad.md`.
- `cad import` no longer reports mechanical bodies imported when a Boolean fusion returned something else
  (os-optics#92): Open CASCADE fused a vendor mount's four touching or overlapping bodies into one inside-out fragment
  of a screw, and light passed through the mount's wall. The union is now checked against its bodies (solid and total
  volumes, points just inside and outside each body); a wrong union is not used: the bodies are meshed on their own and
  those that overlap are fused again by themselves. The facets of every solid must also enclose the volume of the
  bodies they name.
- `os-optics-kit cad inspect|import FILE` imports STEP, IGES and STL parts into a Project or onto a bench (os-optics#92).
  A lens, cylindrical lens, axicon, window, prism or mirror becomes its exact analytic surfaces (planes, spheres,
  cylinders, cones, tori; an asphere only when fitted with `--fit-aspheres`) with the material you name; mounts and other
  mechanical bodies become one opaque `FACET_SOLID` that states its largest chord deviation. Each body is reported
  with its role, basis and deviation; nothing is guessed: no glass without `--material`, no STL accuracy without
  `--chord-deviation` or `--facets exact`, no glass or reflector modelled where the part has none beyond corner
  bevels and 2% gaps (a D-cut, polygonal, holed, voided or off-axis optic is refused; a blind pocket in a lens's outer
  face is warned `SURFACE_PAST_FACE`). STEP and IGES use `cadquery-ocp-novtk` (Open CASCADE), now installed with
  the Kit where a wheel exists. The agent skill routes CAD files to `tools/cad.md`; the guide is `docs/en/cad.md`
  and `docs/zh-CN/cad.md`.
- The DCO sign-off requirement is removed (repository owner's decision): commits need no `Signed-off-by` line, the
  CI check and `scripts/check_dco.py` are gone, and `contrib case` and `contrib tool` no longer sign off their patch.
- CI selects its jobs from the changed files (`scripts/ci_plan.py`): ordinary prose runs no job, and the single
  Engine job is split into an Engine build shared as one wheel, about three test groups, the tools and catalog
  checks, case verification, the browser and presentation tests and the distribution installs. "CI result"
  accepts a run only when every selected job succeeded. `scripts/check_alignment.py --setup-only` prepares the
  environment and catalog without running a check.
- `tests/test_documented_commands.py` parses every documented `os-optics-kit` command (without running it) and
  compiles every Python example in the Markdown pages. It found a broken line continuation in the measured-table
  example of `docs/en/modulator.md`, now fixed.
- The Engine jobs no longer accept the installed Engine by version alone when the selection has no SHA-256 (#59):
  for a baseline change the gate refuses a published release the index lists without one, and
  `scripts/engine_gate.py installed --expect-sha256 ""` fails (`ENGINE_SHA256_MISSING`). Without `--expect-sha256`
  the check still compares the version only.
- "Kit distributions with the selected Engine" installs the selected Engine on the published-release path too (#109):
  for a change to the Engine baseline it constrained nothing, so pip took the newest `os-optics` of the Kit's range
  while the job traced the selected release's fixtures. `scripts/check_prescription_dist.py --engine-version VERSION
  --engine-sha256 DIGEST` constrains pip to `os-optics==VERSION` (or to `--engine-wheel`) and fails unless pip's
  install report has that version and SHA-256; CI passes the version and digest of "Engine under test". Without
  these options the script still installs from the Kit's range.
- CI runs only for pull requests and after their merge to `main`. The weekly scheduled checks (`scheduled.yml`),
  CodeQL's weekly run, the manually dispatched `Released viewer check` workflow and the build-only manual run of
  `release.yml` are removed, and so is `ci.yml`'s unused merge-queue trigger; `release.yml` runs only for a
  published GitHub release. The checks remain available locally: `scripts/check_alignment.py` (`--engine
  VERSION|latest`, `--optional`), `scripts/engine_release.py --candidate latest`, `scripts/report_alignment.py`
  (`--publish` files an observation issue) and `scripts/released_viewer_check.py`.
- The evaluation adapter (and so `os-optics-kit optimize`) reads `paraxial` sources through the session's
  `paraxial_analysis` when the Engine's `EvaluationSession` has it (os-optics#206) (#141): the analysis runs on the
  candidate the session has just evaluated, compiles none of its elements again and leaves the session's Engine
  products in place. With an Engine without the method it calls `os_optics.local.paraxial_analysis` as before, and a
  `paraxial=` function given to `Adapter` still comes first. Values, margins and residuals are unchanged; only the
  time per candidate drops.

## 0.6.0

Kit requires `os-optics>=0.15,<0.16`, verified with os-optics 0.15.0 and catalog release 2026-10-28.1.

### One skill, spatial light modulators and Lens starting points

- `modulator place` and `set-pattern` refuse a `LEVELS` pattern quantized through a response whose level count or
  level phases differ from the one the placed model states at that wavelength (`RESPONSE_NOT_IN_MODEL`; nothing is
  written). The engine reads the levels through the model's response, so before this a measured TABLE given as
  `place --profile ... --response FILE` was placed on the template's LINEAR 2 pi response and the simulated phase was
  wrong without any error (a focal spot instead of a vortex ring). With `place --profile`, a `--response FILE` is now
  the placed device's response: it replaces the template's assumed `phase_responses` in the declared model
  (`device.supplied_response`, recipe `"response": "model"`). The standalone `pattern` command is unchanged.
- `modulator place` and `set-pattern` refuse `--levels` or a `--response` file that they would not apply: without
  `--pattern`, or beside `--pattern uniform` (also in a Python recipe), the supplied table was silently discarded and
  the edit reported `EDITED`, even for a file that does not exist. Both are now `BAD_ARGUMENT` with the working
  command, and nothing is written.
- The kit is one agent skill, `optical-design` (#62). `skills/optical-design/SKILL.md` is a vendor-neutral English
  and Chinese entry (镜头设计、光学设计、光路设计、光路仿真) that routes to compact references: `commands.md`, one
  command reference per tool under `tools/` (the former `skills/<name>/SKILL.md` with their subpages), workflows
  under `workflows/` and the contribution pages under `contrib/`. Domain guides go under `guides/`, linked from
  `commands.md`; none ships yet. Every tool page, subpage and CLI behaviour is kept; the wheel holds one `SKILL.md`.
  - Breaking: `skills.json` and `skills list` have `schema_version` 2 with `skill` (the entry), `references` (name,
    kind, description, version, command, requires, path, pages, tokens, sha256) and `files`; the `skills` array is
    gone, so scripts that read `skills list` `.skills` read `.references` instead.
  - Breaking: the `skills install` result has no `skills` list either. It holds `status`, `dest`, `skill`
    (`optical-design`), `entry`, `references` and the lists `written`, `upgraded`, `unchanged`, `overwritten`,
    `removed`, `kept`, `legacy_removed`, `legacy_kept` and `warnings`.
  - `skills show` prints the entry, `skills show NAME [PAGE]` a reference or its subpage
    (`skills show tolerance compensation.md` still works), `skills show PATH` an indexed file such as `commands.md`.
  - `skills install --dest DIR` writes only `DIR/optical-design/` with `index.json` (the installed references and
    file hashes, `installed_by`); `--dry-run` prints the plan (status `PLANNED`) and writes nothing. `--only` checks
    and writes only the named references; references installed before stay listed in `index.json`, and their
    files are left untouched and unreported, also with `--force`. An upgrade replaces each planned file that is an
    unmodified version the kit shipped, removes unmodified files it no longer ships and keeps modified or foreign
    ones (`kept`). A planned file that differs from every version the kit shipped refuses the install
    (`DEST_FILE_DIFFERS`) unless `--force`; a symbolic link inside `DIR/optical-design/` on the way to a planned
    file refuses it, and so does a `DIR` inside an installed skill folder (`DEST_IS_SKILL_FOLDER`).
  - Upgrading an install of kit 0.5.0 or earlier: an old per-tool folder `DIR/<name>/` is removed only when every file
    in it is an unmodified kit file (`legacy_removed`), otherwise kept whole (`legacy_kept`, warning
    `LEGACY_SKILL_KEPT`); the old `DIR/skills.json` (schema version 1) is removed once none of the folders it lists
    remains, otherwise kept (`legacy_kept`, warning `LEGACY_INDEX_KEPT`). `--only` on such an install also writes
    the references it migrates. The hashes of every shipped version live in `os_optics_kit/skill_history.json`.
  - `skills index --check` also checks the single `SKILL.md`, the entry's front matter and triggers, entry-relative
    links and that every page is reachable from the entry. `templates/SKILL.md` is now `templates/reference.md`;
    `contrib tool` writes `skills/optical-design/tools/<name>.md` and adds its line to `contributed.md` (then
    `contributed-2.md`, ...), which `commands.md` links under "Contributed commands".
- Workflow `lens-starting-point` (#46): start a lens design from a published reference layout, or study one, with
  `os-optics-lens` (`search`, `compare`/`inspect`, `project ID --out P.json`), then `os-optics project check` and a
  baseline run; records the source record and revision and never claims the brief's targets without a run that
  assesses them. Needs `os-optics-lens`.
- Spatial light modulator routing. The `optical-design` description (空间光调制器、数字微镜) and route table
  (空间光调制器) name SLM, LCOS and DMD and route them to `tools/modulator.md`; `compatibility` names os-optics-lc as
  optional, for LCOS cell physics only, and "Start here" names kit cases and os-optics-lens starting points. The new
  subpage `tools/modulator/lcos-dmd.md` (`skills show modulator lcos-dmd.md`, linked from the route table,
  `tools/modulator.md` and `commands.md`) states the routes: a DMD and an LCOS with a known response use the engine
  and the kit only; the separate os-optics-lc library is the optional source of an LCOS response computed from
  liquid-crystal cell physics (`place --model`, or `pattern --response` with the same model), never a DMD route,
  linked by its GitHub guide. The modulator guide has the same "Which package" section in both languages; the READMEs
  list os-optics-lens (lens starting points) and os-optics-lc, and say where a design starts (a case, an
  os-optics-lens prescription or an imported file). AGENT_GUIDE.md has an SLM row; its upgrade note and `guides/`
  aside moved out for budget (the README keeps both).
- CI: new check "Development mains (Kit, Engine and Lens built from source)" on every pull request, push to `main`
  and merge group. The Kit tree under test, os-optics `main` and os-optics-lens `main` are built as wheels into one
  new environment, `scripts/mains_provenance.py` records the three commit SHAs and checks the environment holds those
  wheels, and the complete lens starting-point example (`scripts/lens_workflow_smoke.py`) and
  `tests/test_lens_workflow.py` run with no catalog service. It does not use the engine gate, PyPI, tags or the
  online catalog; the release-baseline engine job no longer installs os-optics-lens.

- `os-optics-kit modulator` prepares spatial light modulators for os-optics `MODULATOR` devices. `profiles` lists
  vendor-neutral templates (LCOS phase 1920 x 1200 and 1920 x 1080 at 8 um, 4K class 3840 x 2160 at 3.74 um; DMD
  1920 x 1080 at 7.56 um and at 10.8 um, +/-12 deg about the diagonal) by mechanism, pitch, resolution and the
  response at or nearest a wavelength, with no engine. `profile NAME` emits one as a `ModulatorModelV1` JSON
  validated with the engine contract (status `DECLARED`, responses `ASSUMED`, the generic values listed in
  `assumptions`). `pattern KIND` generates uniform, blaze, binary-grating/stripes, checkerboard, vortex, lens and
  vortex-blaze patterns for the device grid in the engine convention (row 0 at +Y, column 0 at -X, field times
  `exp(+i phase)`), wraps them, quantizes them through a LINEAR response or by inverting a TABLE (nearest phase
  modulo 2 pi, with the error reported), and writes a pickle-free `.npy` with its SHA-256 and the
  `ModulatorPatternV1` FILE JSON, plus an optional generic 8- or 16-bit grayscale PNG. `profiles` works without
  the engine; `profile` and `pattern` need an os-optics build with the `MODULATOR` model (within
  `os-optics>=0.15,<0.16`). Skill `modulator`, `docs/en/modulator.md`.
- `os-optics-kit modulator place` adds an LCOS or DMD to a Project through the engine's Project operations: a kit
  profile built with the engine's native class (`modulator.lcos_phase` / `modulator.dmd_tilt`), a model file, or a
  catalog product by SKU. `--reflectance` states the reflectance. The pose is `--position` with `--quaternion`, or
  `--face-beam` with `--aoi-deg` and `--tilt-axis-deg`: the face turned toward a beam at a given angle of incidence
  about a chosen in-plane axis, and for a DMD the on and off directions. The pattern options generate the `.npy`
  beside the Project and bind it by SHA-256 (or state a `UNIFORM` pattern). The result is checked with the pattern
  files before it is written; a new pattern file replaces an old one only after the engine accepts the edit, and
  never one the input Project still binds when the edit goes to another file. `set-pattern` changes a placed device's pattern (engine `set_value`). `analyze RUN
  --device ID` summarizes the engine's modulator field analysis: the power basis, incident and delivered power,
  the focal-plane peak and ring diameter, the strongest orders, or the collected power, with bounded powers and
  their reasons, and the model scope (`OUT_OF_MODEL_SCOPE` reasons and failed validity checks). Grating and stripe
  angles that are multiples of 90 deg turn the lattice exactly. Skill `modulator` 0.2.0.
- `modulator analyze --max-order` takes `N` or `P,Q` per axis, as the engine's `ORDERS` request takes `max_order`;
  bad input is `BAD_ARGUMENT`. The documented order analysis of `dmd-diffraction-orders` is now `--orders 8,1
  --max-order 40,6`, the request `check_orders.py` sends (strongest order (32, -4) at 0.20716; the case also checks (33, -4) at 0.08998):
  `--max-order 40` was refused (`MODULATOR_FIELD_GRID_TOO_LARGE`) and one bound small enough to run missed (32, -4).
  A test parses every documented `modulator analyze` command and runs the case's commands on a run of the case.
- Cases can bind modulator pattern files without committing them. `patterns.json` holds each file's recipe;
  `cases patterns NAME --dest DIR` writes the files. `cases verify` and `cases images` regenerate them (a catalog
  product's model from the case's `--catalog`), and
  `verify` reports a SHA-256 that differs from `project.json` as a `MISMATCH` (`patterns.FILE`, with the reason)
  before the run. `cases index --check` reports `PATTERNS` for a committed array or entries that do not match the
  bound files. Skill `run-case` 0.4.0.
- New cases `slm-vortex-fourier` and `dmd-diffraction-orders` (os-optics 0.15.0, no catalog), with new tags
  `spatial-light-modulator`, `dmd` and `vortex-beam`. The first checks a charge +5 vortex on the generic
  1920 x 1200 LCOS: the focal ring of an ideal f = 100 mm lens is 183.49 um against a 183.56 um Hankel integral,
  the winding is +5 (-5 reversed), an 8-pixel blaze puts its first order at +/-0.830 mm (lambda f / P =
  0.831 mm), and the 1920 x 1080 device stays a distinct profile. The second checks 4-on/4-off stripes on the
  generic DMD at 24 deg: on and off light against the law of reflection, a half-on/half-off split (each mirror
  state's cluster 0.46), the order directions and powers against an independent array factor times the mirror
  envelope with per-state flux conservation (within 1 %), an aperture moved across two orders in the far field
  (the near-field geometry out of scope), the trace's upper bounds on the on and off planes against the diffraction
  analysis, and the reflectance removed (absolute powers bounded, relative powers equal). Both rerun `RUN/project.json` with
  identical hashes and switch to a synthetic test catalog product (`OS-OPT-TEST-*`, built in code) with the same
  physics and power accounting.
- `os-optics-kit import-prescription DIR --out PROJECTS` imports every `.zmx`, `.seq` and `.len` in a directory, one
  Project per source stem, and keeps going when a source is refused: exit 0 is `IMPORTED`, exit 2 is `INCOMPLETE`
  with each refusal's code. It writes `import-index.csv` (`source,project,warnings`: the join between a source and the
  Project it became, with the reader's codes for what it had to read differently) and `import-report.json` (every
  source with its status, a refused source's code and problems, and an imported source's `warnings` codes), plus
  `refusal_codes` and `warning_codes` counting sources per reader code. The
  warnings are the part of an import that a refusal used to hide: the source opened, and the report says what the
  reader had to read differently. `warnings_available` says whether the installed reader reports its warnings; with
  a reader that has no `report=` parameter (Engine `main` today) it is `false`, `warning_codes` and each source's
  `warnings` are `null`, and an empty `warnings` cell in the index means not reported rather than none. The
  catalog is loaded once for the batch. A Project is never written over an existing file: names that the output
  file system does not tell apart (`Demo.seq` and `demo.zmx` on Windows or macOS) give the second source
  `TARGET_NAME_CLASH`, and the first Project keeps its contents.
- `os-optics-kit image simulate` projects an angular PNG through field-dependent geometric PSFs. It writes
  floating-point detector weights, an exposure-controlled preview and a per-wavelength energy ledger.
- The cases are re-verified on os-optics 0.15.0 (Engine `main`, the candidate engine of `baseline.json`). Its Engine
  schema 1.13.0 changes every Engine input hash, so each `images.json` records the new run identity, and
  `expected.json`, `cases.json`, `CASE.md` and the README verified-with lines name 0.15.0. Outcomes, target values
  and system views are unchanged; the two three-group-zoom study figures are redrawn because their titles name the
  engine.

### Added

- `os-optics-kit import-prescription FILE` opens sequential `.zmx`, `.len` and `.seq` prescriptions as native Projects. The distribution check installs the Kit wheel and source archive into separate clean environments and traces a real file of each format through the installed commands.

- `os-optics-kit mtf RUN --monitor PLANE` (or `--imaging FILE [--run RUN]`): the engine's optical MTF per spectral
  line as `mtf.csv` (a status per value: `KNOWN`, `NOT_CONVERGED`, `BEYOND_NYQUIST`, the engine's state of a
  declined curve, `ABSENT`), `mtf.json` (run and analysis identity, request, conventions, curves with model basis
  and convergence, image point, fields not analysed with their reason) and one figure per line in the kit themes;
  one in-process imaging analysis, or none with a saved analysis. Optical MTF only: no pixel aperture, sampling or
  SFR, no polychromatic weighting, no PASS/FAIL. Skill `mtf`, `docs/en/mtf.md` (#31).
- `os-optics-kit field-points PROJECT --plane PLANE --out DIR (--angles-deg | --object-heights-mm |
  --image-heights-mm)`: field points of a native Project as copies of its on-axis source turned across the beam
  and aimed at the aperture-stop centre, all in one evaluated Project (the input is never modified; every change is
  listed in `derivation`). Per point: the chief ray's hit point, real image height and angle, a first-order
  comparison (f tan(theta) or m h, not a distortion figure) and, with `--mtf-frequencies`, the tangential and
  sagittal optical MTF of each spectral line, with sampled field minima per line and over all lines (`CONFIRMED`
  only when every sample is exact, else an `UNCONFIRMED` upper bound with what is missing). The report binds the
  input by its sha256, its LF-normalized sha256 (os-optics-lens records) and the Engine's hashes; `--write-run`
  writes a run that `field`, `fans` and `mtf` read. Skill `field-points` with the four field-point traps and the
  Lens record mapping, `docs/en/field-points.md` (#48, #60).
- `os-optics-kit optimize SPEC.json --out DIR`: bounded local optimization of a Project (trf least squares on the
  evaluation adapter's residuals, or SLSQP with every constraint margin >= 0). Finite-difference probes are
  counted, cached and kept in bounds; `max_evaluations` is a hard cap. Writes `spec.json`, `history.jsonl`,
  `result.json` (termination, counts, best/start/closest with active constraints, infeasible reasons, reproduction
  of `best-project.json` in a fresh session, a dense re-check) and `best-project.json`. Exit 0 `CONVERGED`, 1
  `NO_FEASIBLE`, 2 `STOPPED` (also when trf converges just outside an active constraint: `CONVERGED_INFEASIBLE`), 130
  interrupted. Skill `optimize`, `docs/en/optimize.md`, case specs in
  `interop-optimization/studies` and `aspheric-lens/studies` (#33).
- `os_optics_kit.imaging_results`: one reader of the imaging analysis (lines, curves with their state, convergence
  and a usable flag, values with a status, scalars, fields not analysed) used by `mtf`, `field-points`, `sfr`, the
  evaluation adapter and the case figure scripts.
- Evaluation adapter: `paraxial`, `solids` and `rays` quantity sources; pupil-ray counts on spot readings with
  `Problem.ray_loss` (`infeasible` / `report`); MTF requests narrowed to the fields and lines every constraint
  names (#33).
- `edit`: `set_optical_model_value {model_id, path, value}` sets one number of a declared optical model by JSON
  pointer; `sensitivity`, `tolerance` and `optimize` read its nominal from the base Project (#33).
- `view`: agent-readable state on `#app`, each attribute the value of the same `/api/snapshot` field
  (`data-result-mode`, `data-computed`, `data-freshness`, `data-project-hash`, `data-execution-outcome`,
  `data-requirement-outcome`, `data-power-available`, `data-power-conserved`, `data-branch-count`,
  `data-geometry-only`, `data-drawable-ray-count`); the active 3D frame states `data-camera` (`carried` or
  `default`). Documented in `docs/en/viewer.md`, "What an agent can read" (#45).
- `scripts/released_viewer_check.py` and the `Released viewer check` workflow (`workflow_dispatch`, Linux and
  Windows): the published os-optics and os-optics-kit wheels (SHA-256 checked against PyPI) in a fresh environment
  outside the checkout, a saved run, a Project edit and a re-run followed in one Chrome page; the page, `/api/snapshot`
  and the engine's `results` commands compared at each step, with a JSON record of every check (pass, fail or a
  known defect of the release) and a screenshot per revision. `--kit-source DIR` checks a build of a branch.
  `OUT_DIR` must be new, empty or one the script wrote before (only the entries of its
  `released-viewer-check-files.json` index are removed); `OUT_DIR` and `--work-dir` must not overlap each other,
  the checkout or `--kit-source` (links, junctions and letter case resolved, and a directory not created yet compared
  through its deepest existing ancestor); anything else exits 4 untouched.

### Changed

- The sonnar-telephoto-lens, aspheric-lens and midwave-infrared-imager figure scripts run the imaging analysis
  in-process and read it through `imaging_results`; achromatic-imaging's `analysis.py` reads its MTF curves the
  same way. Recorded figures are unchanged (#31).
- The `field`, `fans` and `sfr` skills point to `mtf` for MTF curves; `field` points to `field-points` for
  creating field points. `field_aberrations` exposes `stop_crossings` and `paraxial_efl`;
  `workflow_common.prepare_output` holds the output-directory rule of `mtf`, `field-points` and `optimize`
  (`--overwrite` removes only what the run writes; an input it would replace or remove is `OUTPUT_IS_INPUT`);
  `geometry3d` holds the quaternion helpers.

### Fixed

- `sfr --design` no longer takes a curve the engine declines (a geometric MTF outside its regime, the curves of a
  stand-in pupil) although os-optics 0.14 keeps its array: `DESIGN_CURVE_UNAVAILABLE` with the engine's state and
  reason (#31).
- `view` keeps the camera across revisions: a Project edit that withholds the rays (stale run) and the re-run that
  brings them back are drawn through the camera of the previous frame, moved or not, instead of the engine's
  default framing of the new scene, which turned with the beams; a geometry-only view of a historical run starts on
  that run's view directions, and its default framing box follows the engine's rule (the source placeholder and far
  planes left out) (#45).
- `view`: a hidden badge is empty and `aria-hidden` (`#badge-conserved`, `#badge-freshness`, `#badge-geom-only`,
  `#badge-schematic`, the syncing overlay): on a stale run the DOM no longer holds "Power conserved" or the
  previous freshness from the last computed snapshot (#45).
- `docs/en/viewer.md` and `docs/zh-CN/viewer.md` install plain `os-optics` (not `os-optics[protected]`).

## 0.5.0

Requires `os-optics>=0.14,<0.15`; verified with os-optics 0.14.0 and catalog release 2026-10-28.1. Every case
is re-recorded on os-optics 0.14.0.

### Added

- `zoom`: positions of two moving groups per requested focal length with the focus held on a fixed image plane,
  solved by continuation from known anchors with the engine's paraxial analysis; writes a Project with one named
  configuration per sample, a trajectory with achieved EFL, focus error, travel and clearance per sample, and
  optionally a sweep study of the configurations (`docs/en/zoom.md`, case `three-group-zoom`).
- `os-optics-kit fans RUN --monitor PLANE`: ray fans of a saved run at an image plane, per field point and
  wavelength: transverse and longitudinal aberration and per-ray OPD across the pupil, read from the run's published
  ray data (nothing is traced again), with the engine's spot and OPD numbers beside them. Skill `fans`.
- `os-optics-kit field RUN --monitor PLANE`: field curvature and distortion of a saved run per field point and
  wavelength: image height, distortion against `EFL tan(theta)` with both heights on one plane (by default the
  engine's paraxial EFL and rear focal plane per wavelength, each chief ray carried to that plane; with `--efl`, the
  stated EFL on the measurement plane), tangential and sagittal focus and astigmatism, the chief ray's crossing of the
  aperture stop, and every declared field without a row in `unreached_fields` with its reason. Skill `field`.
- Tolerance compensation: an optional `compensation` object in a `tolerance` spec names compensators (edit ops with
  `"$value"`, a unit, a nominal and bounds) and an objective over the study's targets. Each sample is then reported
  as built and compensated (`result_stage`), the compensators are solved within their bounds, and a solve that does
  not succeed keeps the as-built result with a reason code (`NOT_CONVERGED`, `BOUNDS_HIT`, `WORSE_THAN_AS_BUILT`,
  ...). `--no-compensation` ignores the object. Examples: `cases/expansion-focus/studies/tolerance_expander_refocus.json`
  and `cases/mirror-alignment/studies/tolerance_alignment_compensated.json`.
- Evaluation adapter (`os_optics_kit.study.evaluation_adapter`): a Python interface from named, bounded variables to
  scaled objective and constraint residuals of a design, on the engine's evaluation session, for an external solver.
  Every candidate returns a result; one the engine cannot evaluate carries a reason code. Example:
  `cases/expansion-focus/adapter_example.py`.

### Changed

- Cases: every case is re-recorded on os-optics 0.14.0 with catalog release 2026-10-28.1. Cases first recorded on
  os-optics 0.13 state the assumptions those records made: vacuum (`environment.pressure_pa` 0) and, where the Project
  declares its glass, lossless glass (`absorption_coefficient_per_mm` 0); their target and imaging values are
  unchanged. mirror-alignment and polarization-control run in standard air with identical values. beam-expander's run
  status is `UNKNOWN` on os-optics 0.14 (the catalog's N-BK7 states no bulk loss) with its target and studies
  unchanged; aspheric-lens, midwave-infrared-imager and sonnar-telephoto-lens now complete (`COMPLETED`, was
  `PARTIAL`); cylindrical-light-sheet is rebuilt by the 0.14 lens builder in standard air (entrance radius
  25.979142 mm) and its table re-recorded.
- `study run DIR` uses the evaluator the study records (a compensated tolerance study records its own); a different
  `--evaluator` is refused with `EVALUATOR_MISMATCH`, and printed `next` commands name the recorded evaluator.
- The kit requires `os-optics>=0.14,<0.15`.
- The four interop cases' requirement files ask for `os-optics-kit>=0.5,<0.6`, which installs with os-optics 0.14.

### Fixed

- `zoom`: a sample no anchor agreement confirms is `UNVERIFIED` (reason `CONTINUITY_UNVERIFIED`): after a march fails
  the agreement check at the next anchor, the samples between the two anchors, and those marched outward from an end
  anchor whose only check failed, no longer pass; `continuity` in the trajectory, summary and report names each break.
- `zoom`: the solved model is the exported Project. An optical element before the image plane that is in no group and
  whose aperture reaches the axis is refused with `UNGROUPED_PATH_ELEMENT` (with the groups' and the full path's EFL),
  and an `image_plane.position_mm` that misses the Project's observation behind the last group is refused with
  `IMAGE_PLANE_MISMATCH`, both before anything is written. A cylindrical, biconic or toroidal element the paraxial
  analysis takes only with a section axis counts as an element on the path (it was skipped with the detectors and
  apertures, #50). The summary, `trajectory.json` and `report.md` name the observation the focus is held on and the
  observations the Project's targets measure on, and say so when they differ (#58).
- CI: the engine job installs exactly the engine the gate selects from `baseline.json` (pinned with `==`) and shows
  the installed os-optics version, wheel and SHA-256 in its summary; a change to `scripts/engine_gate.py` verifies
  every case.
- Tolerance compensation: `--resume` runs the compensated samples again when the objective, a compensator (ops,
  nominal, bounds, tolerance, unit, name) or a solver setting changed, and keeps them when only a description changed;
  a sample interrupted during its solve runs again instead of being recovered without its compensation; with
  `--workers`, `--time-limit-s` applies to each Engine run of a compensated sample (the worker stop allows
  `compensation.max_evaluations + 2` runs).
- `field`: the chief ray's stop offset is measured from the centre of the stop's opening (`opening_center_mm`) in the
  design frame, and the crossed stop is identified by its Engine surface id, so a stop holding a sample is recognised;
  an unresolved crossing or stop geometry reads `CHIEF_RAY_STOP_UNRESOLVED`. The result lists `aperture_stops`. A plane
  that only reflected paths reach is refused with `REFLECTED_PATH_UNSUPPORTED`.
- `fans`: the engine's imaging spot is set beside a path's fans only when the imaging document is of the same run,
  plane, source, wavelength, route and crossing; otherwise the fans are kept and `engine.spot_rms_comparison` gives the
  reason (`IMAGING_CROSSING_MISMATCH`, `IMAGING_PATH_MISMATCH`, `IMAGING_RUN_MISMATCH`, ...).
- `zoom`: an anchor outside the requested focal-length range no longer widens the pass intervals or coverage or changes
  the counts, step statistics, worst values or status; it still seeds the solve and the branch check and is reported
  under `anchors_outside_range`.
- Evaluation adapter: finite residuals whose `objective` or `residual_objective` exceeds the float range give an invalid
  result with the reason `AGGREGATE_NOT_FINITE` instead of a valid one with an infinite objective; the `OUT_OF_BOUNDS`
  residual growth keeps the sum of squares within half the float range; every result serializes with
  `json.dumps(..., allow_nan=False)`.
- `summary`, `compare`, `report`, `edit --run` and `study run --resume` check a saved run's files against their
  recorded hashes again: with os-optics 0.14 the engine reads a run as stored unless asked to verify it. A run whose
  files do not verify is `HISTORICAL` (`RUN_UNVERIFIED`) and is never adopted as a study sample.
- `edit` refuses an edited Project that does not pass the engine's check (`PROJECT_REJECTED` with the check's
  problems) instead of failing with `KeyError` on os-optics 0.14.
- The ideal expander and focus design (`optical_designs.expander_focus`, used by the `expansion-focus` workflow)
  states a vacuum environment (`optical_designs.EXPANDER_FOCUS_ENVIRONMENT`), the medium of its closed-form
  Gaussian reference: os-optics 0.14 propagates a Project that states no environment in standard air. The
  `expansion-focus` case Project is that design again and the case is recorded on os-optics 0.14.0.

## 0.4.0

Requires `os-optics>=0.13,<0.14`; verified with os-optics 0.13.0 and catalog release 2026-10-28.1.

### Added

- Study execution (`os_optics_kit.study`): `sweep`, `sensitivity`, `tolerance`, `study candidates` and the design
  workflows of the cases plan their samples as requests, execute them through one executor and aggregate the saved
  records. A study run with several workers equals the serial run: sample ids, values and result hashes come from
  the plan, not from scheduling.
- `--workers N|auto`, `--resume`, `--plan-only`, `--time-limit-s` and `--max-memory-mib` on `sweep`,
  `sensitivity`, `tolerance` and `study candidates`; `--workers N|auto` on the design workflows of the cases.
- `os-optics-kit study run | status | aggregate | candidates | bench`: execute a saved plan, inspect a study,
  rebuild its tables without running the Engine, compare a set of Project files, and measure how worker processes
  scale on your machine.
- Study directory: `study.json` (plan hash, Engine version and build, catalog release, kit version), `plan.jsonl`,
  `requests/`, `journal.jsonl`, `samples/<id>/sample.json`. `--resume` reuses a sample only when its request, the
  Engine build and the catalog release are unchanged.
- `sweep` takes any number of parameters. `plot sweep --fix NAME=VALUE` (asset key `fix` in `present`) plots a
  slice; a selection that leaves more than two parameters free is refused with `PLOT_NEEDS_SLICE`, which names
  them and their value counts.
- Value kinds of target values: study tables add `target:<id>:value_kind` (`EXACT`, `BOUNDED`,
  `QUANTITY_UNKNOWN`, `OUTSIDE_MODEL`, `UNDECIDED`, `NO_VALUE`). `value_use: "reported"` in sweep, sensitivity and
  tolerance specs and `compare --value-use reported` use every finite value and state the kinds used; the default
  `exact` uses `EXACT` values only, as before.
- Study rows `execution_outcome` and `budgets_exhausted`, counts `by_execution`, and the sweep constraint
  `{"execution": ["COMPLETED"]}`, which makes only runs that reached no compute budget feasible.
- `sensitivity` and `tolerance`: an omitted `nominal` of a parameter with `set_*` ops is read from the base Project
  (`nominal_source` in `study.json` and `summary.json`); ops whose fields hold different base values refuse the
  parameter (`NOMINAL_AMBIGUOUS`).
- `sensitivity` accepts one step size per parameter: 1 + 2N runs, no step-consistency check (flag
  `STEP_CHECK_UNAVAILABLE`).
- `--overwrite` on `cases verify --out` (replaces the case's run only) and `measurements --out` (replaces the five
  files it writes; other files stay).
- Skill `study`; guide "Studies: plan, execute, aggregate, present" (`docs/en/studies.md`, `docs/zh-CN/studies.md`).
- Cases `achromatic-imaging`, `aspheric-lens`, `bounded-aberration-correction`, `cylindrical-light-sheet`,
  `focus-requirement`, `midwave-infrared-imager`, `phase-only-flat-top`, `sonnar-telephoto-lens` (18 in total).
- `os-optics-kit sfr IMAGE --roi X,Y,W,H --out DIR`: slanted-edge SFR (ISO 12233 e-SFR) of one image region, with
  the edge angle, fit residuals, `sfr50`, SFR at Nyquist and diagnostics; `--design` puts a saved
  `os-optics results imaging` MTF on the same axes and states the input differences. No Engine run is needed;
  PNG and TIFF input and the plots need `os-optics-kit[plot]`, and without numpy the command refuses with
  `NUMPY_MISSING`. Skill `sfr` (17 skills) and the guide "Measure slanted-edge SFR" (`docs/en/sfr.md`,
  `docs/zh-CN/sfr.md`).
- Case taxonomy: every case states a `class` (`lens`, `free-space`, `integrated-path`), one to three `domain`
  values, `provenance`, `publication`, an optional `source` and tags from a closed vocabulary; the scale band is
  derived from `project.json`. `cases list` filters by `--class`, `--domain`, `--provenance`, `--publication`,
  `--scale`, `--tag` and `--catalog`; `cases vocabulary` prints the values. Guide "Case library"
  (`docs/en/case-library.md`, `docs/zh-CN/case-library.md`).
- Case images: `images.json` records every image of a case with its SHA-256, the Engine options of each system
  view and the run it was drawn from. `cases images NAME` renders the system views with the Engine's browser-free
  snapshot (`os-optics view RUN --no-browser --snapshot`) and records them; `cases images NAME --figure
  images/X.png --script SCRIPT.py` records a figure drawn by a case script. A case has at most five images: one to
  three system views (a 3D view first, the section of a lens) and at most three figures, PNG of at most 400 KiB.
- `cases verify` compares the run identity recorded in `images.json` (`project_hash`, `engine_input_hash`) with
  the fresh run, so a case's images come from the design that verifies; `--jobs N` verifies up to N cases at once.
- `contrib case` takes `--class`, `--domain`, `--tags`, `--provenance`, `--publication` and `--source`, renders
  the system views, writes `images.json`, `README.md` and `README.zh-CN.md`, and adds `cases.json` and the README
  case tables to the patch. `python scripts/case_tables.py --write | --check` generates the case tables of both
  READMEs from `cases.json`.
- A planned study with nothing to read is refused by `study aggregate`, `plot sweep`, `report`, `compare` and
  `present` with the command to run next: `STUDY_NOT_RUN` (no sample has a result), `STUDY_INCOMPLETE` (executed in
  part and not aggregated since), `STUDY_NOT_AGGREGATED` (every sample has a result, no `summary.json`).
  `study aggregate` of a study executed in part tabulates what ran and exits 2 with status `INCOMPLETE`, the
  samples without a result and the `next` command. `study status` reports `progress` (`NOT_RUN`, `PARTIAL`,
  `EXECUTED`) and the `next` command.

### Changed

- The requirement class of a run (`summary`, `edit --run`, study outcomes) is the class of its selected targets'
  assessments; a target a reached budget left undecided keeps the run `UNKNOWN`. An unmet target makes the run
  `FAIL` also when another target is outside its model. A run whose selected targets are all assessed
  `NOT_APPLICABLE` is `UNKNOWN` (exit 2; it was `NOT_APPLICABLE`, exit 0), as under the os-optics `requirements`
  exit contract. A `PARTIAL` run is never `PASS` or `NOT_APPLICABLE` (`UNKNOWN` when its targets are all met or
  none is selected, as before) and exits 3 whatever its class (it exited by its class), the os-optics
  `requirements` code for a calculation that did not complete. `outcome.execution` and the budgets stay beside
  the class; a `FAILED` or `CANCELLED` run is still an error (exit 4).
- `sweep`, `sensitivity` and `tolerance` write a study directory with the files above next to the tables and
  reports they wrote before. The tables list the samples in plan order.
- `max_evaluations` is optional in sweep, sensitivity and tolerance specs (absent: no cap); `--max-evaluations` of
  the design workflows defaults to no bound. A stated cap is checked before any run, as before.
- A study value whose Project cannot be built is one refused sample (stage `build`); the other values run.
- A study interrupted with Ctrl-C exits 130 and prints the command that resumes it. A refused design, a time or
  memory limit or a lost worker fails its own sample; the other samples complete.
- A study directory is owned by one execution; a second run, aggregation or re-plan is refused (`STUDY_RUNNING`),
  and a file system without file locks is refused (`STUDY_LOCK_UNAVAILABLE`).
- `summary`, `compare` and `report` read a run whose files do not match their recorded hashes as stored, with
  `integrity.consistent: false` and the problems (`summary` also writes a `RUN_INTEGRITY_FAILED` warning to
  stderr); they refused it before. `--resume` never reuses such a run.
- `compare STUDY --project` and `report` give a study one freshness record against the current Project
  (`study_freshness`); samples are labelled `HISTORICAL` only when the study is.
- `cases verify` and `contrib case` run each case once with `os-optics project run`. `expected.json` schema 2
  records the execution outcome and every target assessment in place of the aggregate status; a schema 1 file is
  refused with `EXPECTED_SCHEMA` (`cases verify NAME --update-expected` writes the new one). `contrib case`
  packages a `PARTIAL` run with the warning `RUN_EXECUTION_PARTIAL`.
- `cases.json` is index schema 2: each entry adds `class`, `domain`, `provenance`, `publication`, `source`,
  `scale` and `images`. Every case has `README.md` and `README.zh-CN.md`, which show exactly the images recorded in
  `images.json` and link each other; `cases index --check` checks the record, the files and both READMEs. The
  lens model of `focus-requirement` is named after its 50 mm focal length (`ideal-f50`); its targets and outcome
  are unchanged.

### Fixed

- Chinese figures on macOS and Windows: `present` finds the Chinese fonts these systems ship (PingFang SC,
  Hiragino Sans GB, Heiti SC, Songti SC, Microsoft YaHei, SimHei, DengXian, SimSun and others), uses a family's
  light face when it has no regular one, reads the indexed face of a `.ttc` collection, and otherwise uses
  installed fonts that draw Chinese; `FONT_MISSING` remains for a system without one. The contact sheet keeps
  families installed only in a light face.
- A targets plot in a short panel keeps its value axis in proportion to the values; panels whose labels still do
  not fit are listed in `details.labels_cramped`. Shared-axis captions print display units (`µm`, not `um`).
- The gallery shows animation controls below the video instead of over its last line.
- The Chinese playback title of a parameter animation is a complete phrase.

Studies saved by 0.3.0 are still read by `plot`, `report`, `compare` and `present`; they hold no plan, so run them
again to use `--resume`.

## 0.3.0

Requires `os-optics>=0.13,<0.14`; verified with os-optics 0.13.0 and catalog release 2026-10-28.1.

### Added

- `os-optics-kit present`: presentation material from saved results, with themes, languages, figure sizes and
  display units from a saved configuration; an offline gallery and a portable bundle; comparison figures and
  multi-panel layouts; orbit, camera-transition and parameter-sample animations.
- Skill `present`: prepare, restyle and hand over presentation assets.

### Fixed

- Scheduled compatibility checks no longer open duplicate observation issues.

## 0.2.0

Requires `os-optics>=0.13,<0.14`; verified with os-optics 0.13.0 and catalog release 2026-10-28.1.

### Changed

- Moved to os-optics 0.13. `summary`, `edit --run` and the studies read 0.13.0 results: a partial run is
  `UNKNOWN` (exit 2) even when its targets are met; a failed or cancelled run is an error (exit 4).
- Cases verified against os-optics 0.13.0; their results equal those of 0.12.0.
- Runs made with os-optics 0.12.0 read as not current: run the Project again.

### Added

- `render`: the Optical Simulation View at a chosen camera pose (`os-optics-kit[render]`), with the skill `render`.

## 0.1.0

Requires `os-optics>=0.12,<0.13`; verified with os-optics 0.12.0 and catalog release 2026-10-28.1.

First release: tools (Project edits, parameter sweeps, run comparison, plots, reports, sensitivity and tolerance
studies, catalog candidates, measurement processing), 10 engine-reproducible cases, 13 agent skills with a
machine-readable index, and `os-optics-kit contrib case` / `contrib tool`.
