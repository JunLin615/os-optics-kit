# optical-design: commands

Prefix commands with `os-optics-kit`.

## Start a design

- `tools/architecture.md` — `architecture` — build lens starts.
- `workflows/delivery-depth.md` — none — depth, when to stop.
- `workflows/run-case.md` — `cases list|show|copy|verify` — cases.
- `workflows/lens-starting-point.md` — `os-optics-lens search|project` — published lenses.
- `tools/import-prescription.md` — `import-prescription FILE|DIR` — .zmx, .seq, .len to Projects.
- `tools/export.md` — `export zmx|compare|manufacturing` — .zmx, check, lens table.
- `tools/cad.md` — `cad inspect|import FILE` — STEP, IGES, STL parts.
- `tools/cad/export.md` — `cad export P.json --lens ID` — STEP, ISO 10110.
- `tools/dfx.md` — `dfx check P.json` — DFM/DFA/DFT and pose checks.
- `tools/candidates.md` — `candidates --category ...` — catalog parts passing filters.

## Edit and run

- `tools/edit.md` — `edit P.json --describe|--edits OPS.json` — IDs, units, edits by ID.
- `tools/summary.md` — `summary RUN` — targets, power, integrity.
- `tools/compare.md` — `compare A B` — what an edit changed.
- `workflows/design-tree.md` — `node` — requirement, solutions, nodes: the steps.
- `tools/node.md` — `node status|commit|solution|mark` — the design tree.
- `tools/requirement.md` — `requirement list|new|use|set` — outside a host.
- `tools/mode.md` — `mode` — design mode.
- `workflows/design-team.md` — `team` — coordinated design and review, `workflows/optical-review.md`,
  `workflows/mission-review.md`, `guides/knowledge.md`, `tools/team.md`.
- `guides/context-budget.md` — none — keep output small. `guides/project-schema.md` — Project fields.
- `tools/view.md` — `view P.json|RUN` — 3D viewer; `--live`.
- `tools/live.md` — `live run P.json` — feed, scene style.

## Studies

- `tools/sweep.md` — `sweep SPEC.json` — grids.
- `tools/sensitivity.md` — `sensitivity SPEC.json` — target response.
- `tools/tolerance.md` — `tolerance SPEC.json` — seeded samples.
- `tools/optimize.md` — `optimize SPEC.json` — bounded, robust.
- `tools/zoom.md` — `zoom SPEC.json` — group positions.
- `tools/study.md` — `study run|status|aggregate|candidates` — resumable runs.
- `tools/jobs.md` — `jobs run STATE` — CPU budget.

## Imaging analysis

- `tools/zos.md` — `zos` — OpticStudio reports and local jobs.
- `tools/mtf.md` — `mtf RUN --monitor PLANE` — per-line or polychromatic MTF.
- `tools/field.md` — `field RUN` — field curvature and distortion.
- `tools/field-points.md` — `field-points P.json` — stop-aimed field points, MTF.
- `tools/fans.md` — `fans RUN` — ray fans and OPD.
- `tools/image.md` — `image simulate RUN IMG` — field PSFs.
- `tools/sfr.md` — `sfr IMG` — slanted-edge SFR vs MTF.

## Results and presentation

- `tools/plot.md` — `plot sweep|power|bars|histogram PATH` — plot saved results.
- `tools/report.md` — `report RUN|STUDY` — Markdown, JSON.
- `tools/figure.md` — `figure SOURCE` — editable optical sections.
- `tools/render.md` — `render RUN` — 3D figures (Chrome).
- `tools/present.md` — `present init|build|list|bundle` — slides, gallery.

## Measurements and devices

- `tools/measurements.md` — `measurements DATA.csv` — fit detector data.
- `tools/modulator.md` — `modulator profiles|pattern|place|analyze` — SLM: LCOS, DMD;
  which package: `tools/modulator/lcos-dmd.md`.

## Domain guides

- `guides/delivery.md` — portfolios, imaging.

## Contribute

- `contrib/contrib-case.md` — `contrib case P.json --name NAME` — add case.
- `contrib/contrib-tool.md` — `contrib tool HELPER.py --name NAME` — add tool.

## Contributed commands

Commands added with `contrib tool`: `contributed.md`.
