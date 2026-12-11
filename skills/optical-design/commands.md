# optical-design: commands

Every reference, one line each: page — command — use. Kit commands start with `os-optics-kit`; `--help` lists
options. Read the page before its command.

## Start a design

- `workflows/run-case.md` — `cases list|show|copy|verify` — copy, run and check a worked case.
- `workflows/lens-starting-point.md` — `os-optics-lens search|inspect|project` — a published lens as a starting point.
- `tools/import-prescription.md` — `import-prescription FILE|DIR` — .zmx, .seq, .len to native Projects.
- `tools/export.md` — `export zmx|tolerance-report` — .zmx; tolerance budget.
- `tools/cad.md` — `cad inspect|import FILE` — STEP, IGES, STL parts: exact optics, opaque mounts.
- `tools/cad/export.md` — `cad export P.json --lens ID --out DIR` — lens STEP solids and ISO 10110 drawings
  (PDF, DXF).
- `tools/dfx.md` — `dfx check P.json --family dfm,dfa,dft` — opt-in manufacture, assembly and test screening
  against a capability profile; editing limits: `tools/dfx/profile.md`.
- `tools/candidates.md` — `candidates --category ...` — catalog parts that pass filters.

## Edit and run

- `tools/edit.md` — `edit P.json --describe|--edits OPS.json` — IDs, units, edits by ID.
- `tools/summary.md` — `summary RUN` — execution, target assessments, power budget, integrity.
- `tools/compare.md` — `compare RUN_A RUN_B` — what an edit changed; freshness.
- `tools/node.md` — `node commit|diff|checkout` — milestones with metrics, evidence.
- `tools/view.md` — `view P.json|RUN` — live read-only 3D viewer; `--live` broadcast.
- `tools/live.md` — `live run P.json --out-dir RUN`, `live demo` — a run with a live feed; a demo broadcast.

## Studies

- `tools/sweep.md` — `sweep SPEC.json` — one- or two-parameter grid.
- `tools/sensitivity.md` — `sensitivity SPEC.json` — which parameters a target depends on.
- `tools/tolerance.md` — `tolerance SPEC.json` — seeded samples, optional compensation.
- `tools/optimize.md` — `optimize SPEC.json` — bounded local optimization.
- `tools/zoom.md` — `zoom SPEC.json` — moving-group positions per focal length.
- `tools/study.md` — `study run|status|aggregate|candidates` — parallel, resumable evaluations.

## Imaging analysis

- `tools/mtf.md` — `mtf RUN --monitor PLANE` — optical MTF per spectral line.
- `tools/field.md` — `field RUN --monitor PLANE` — field curvature and distortion.
- `tools/field-points.md` — `field-points P.json --plane ID` — stop-aimed field points, chief rays, MTF.
- `tools/fans.md` — `fans RUN --monitor PLANE` — ray fans and OPD.
- `tools/image.md` — `image simulate RUN IMG` — an image through field-dependent PSFs.
- `tools/sfr.md` — `sfr IMG --roi X,Y,W,H` — slanted-edge SFR against design MTF.

## Results and presentation

- `tools/plot.md` — `plot sweep|power|bars|histogram PATH` — plots of saved results.
- `tools/report.md` — `report RUN|STUDY` — Markdown and JSON report.
- `tools/render.md` — `render RUN` — presentation-grade 3D figures (Chrome).
- `tools/present.md` — `present init|build|list|bundle` — slides, gallery, bundle.

## Measurements and devices

- `tools/measurements.md` — `measurements DATA.csv` — background, fit, residuals of detector data.
- `tools/modulator.md` — `modulator profiles|pattern|place|analyze` — SLM: LCOS and DMD models and patterns;
  which package: `tools/modulator/lcos-dmd.md`.

## Contribute

- `contrib/contrib-case.md` — `contrib case P.json --name NAME` — a design as a kit case.
- `contrib/contrib-tool.md` — `contrib tool HELPER.py --name NAME` — a helper as a kit command.

## Contributed commands

Commands added with `contrib tool`: `contributed.md`.
