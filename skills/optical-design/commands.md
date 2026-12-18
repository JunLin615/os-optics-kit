# optical-design: commands

Page — command — use. Kit commands start with `os-optics-kit`; `--help` lists options.

## Start a design

- `workflows/run-case.md` — `cases list|show|copy|verify` — copy, run, check a worked case.
- `workflows/lens-starting-point.md` — `os-optics-lens search|inspect|project` — a published lens as a start.
- `tools/import-prescription.md` — `import-prescription FILE|DIR` — .zmx, .seq, .len to Projects.
- `tools/export.md` — `export zmx|tolerance-report` — .zmx; tolerance budget.
- `tools/cad.md` — `cad inspect|import FILE` — STEP, IGES, STL parts: exact optics, opaque mounts.
- `tools/cad/export.md` — `cad export P.json --lens ID` — lens STEP solids, ISO 10110 drawings.
- `tools/dfx.md` — `dfx check P.json` — manufacture, assembly, test screening.
- `tools/candidates.md` — `candidates --category ...` — catalog parts passing filters.

## Edit and run

- `tools/edit.md` — `edit P.json --describe|--edits OPS.json` — IDs, units, edits by ID.
- `tools/summary.md` — `summary RUN` — execution, targets, power, integrity.
- `tools/compare.md` — `compare RUN_A RUN_B` — what an edit changed.
- `workflows/design-tree.md` — `node` — requirement, solutions, nodes: the steps.
- `tools/node.md` — `node status|commit|solution|mark` — the design tree.
- `tools/requirement.md` — `requirement list|new|use|set` — outside a host.
- `tools/mode.md` — `mode` — the user's design mode.
- `workflows/design-team.md` — `team` — long design as a team; `workflows/optical-review.md`,
  `workflows/mission-review.md`, `guides/knowledge.md`, `tools/team.md`.
- `guides/context-budget.md` — none — keep output small.
- `tools/view.md` — `view P.json|RUN` — read-only 3D viewer; `--live` broadcast.
- `tools/live.md` — `live run P.json`, `live demo` — a run with a live feed.

## Studies

- `tools/sweep.md` — `sweep SPEC.json` — 1- or 2-parameter grid.
- `tools/sensitivity.md` — `sensitivity SPEC.json` — what a target depends on.
- `tools/tolerance.md` — `tolerance SPEC.json` — seeded samples, optional compensation.
- `tools/optimize.md` — `optimize SPEC.json` — bounded local optimization.
- `tools/zoom.md` — `zoom SPEC.json` — moving-group positions per focal length.
- `tools/study.md` — `study run|status|aggregate|candidates` — parallel, resumable runs.

## Imaging analysis

- `tools/mtf.md` — `mtf RUN --monitor PLANE` — optical MTF per spectral line.
- `tools/field.md` — `field RUN` — field curvature and distortion.
- `tools/field-points.md` — `field-points P.json` — stop-aimed field points, MTF.
- `tools/fans.md` — `fans RUN` — ray fans and OPD.
- `tools/image.md` — `image simulate RUN IMG` — an image through field PSFs.
- `tools/sfr.md` — `sfr IMG --roi X,Y,W,H` — slanted-edge SFR vs design MTF.

## Results and presentation

- `tools/plot.md` — `plot sweep|power|bars|histogram PATH` — plots of saved results.
- `tools/report.md` — `report RUN|STUDY` — Markdown and JSON report.
- `tools/render.md` — `render RUN` — 3D figures (Chrome).
- `tools/present.md` — `present init|build|list|bundle` — slides, gallery, bundle.

## Measurements and devices

- `tools/measurements.md` — `measurements DATA.csv` — fit and residuals of detector data.
- `tools/modulator.md` — `modulator profiles|pattern|place|analyze` — SLM: LCOS, DMD;
  which package: `tools/modulator/lcos-dmd.md`.

## Contribute

- `contrib/contrib-case.md` — `contrib case P.json --name NAME` — a design as a kit case.
- `contrib/contrib-tool.md` — `contrib tool HELPER.py --name NAME` — a helper as a kit command.

## Contributed commands

Commands added with `contrib tool`: `contributed.md`.
