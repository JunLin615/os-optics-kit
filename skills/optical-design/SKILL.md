---
name: optical-design
description: Optical and lens design and simulation on this device with the os-optics engine and the os-optics-kit CLI. Use for lens design, optical design, optical layout or optical path design, ray tracing, optical simulation, beam expanders, Gaussian beams, imaging and MTF, tolerance, sensitivity, optimization, zoom, catalog parts, lens starting points and prescriptions (.zmx, .seq), plots and reports. 中文：镜头设计、光学设计、光路设计、光路仿真、光学仿真、初始结构、扩束、MTF、公差、优化。
license: MIT
compatibility: Python 3.11+; os-optics>=0.15,<0.16 engine with the os-optics-kit CLI; os-optics-lens for lens starting points.
---

# optical-design

The `os-optics` engine computes; `os-optics-kit` commands edit, study, analyse and present. Run the engine; do
not write an ad-hoc ray tracer.

## Start here

1. Discover the install: `os-optics doctor`, `os-optics capabilities`, `os-optics-kit --help`, `COMMAND --help`.
2. Establish units and targets: wavelength (nm), power (W), beam radius and positions (mm), object IDs, the
   user's actual target bounds. Record every assumption.
3. Pick a path: a worked case, a lens starting point, an imported prescription or `os-optics project example`.
4. Loop: `os-optics project check P.json`, `os-optics project run P.json --out-dir RUN`,
   `os-optics-kit summary RUN`, edit by ID, rerun or study.

## Route by task

| Task | Read |
| --- | --- |
| Worked design: beam expander, focusing, imaging, polarization (光学设计、光路设计、扩束、案例) | `workflows/run-case.md` |
| Lens design from a published prescription, starting point (镜头设计、初始结构) | `workflows/lens-starting-point.md` |
| Import .zmx, .seq, .len (导入) | `tools/import-prescription.md` |
| Describe IDs and units, edit by ID (修改) | `tools/edit.md` |
| Run, ray tracing, spot, outcome, compare runs, 3D view (光路仿真、光线追迹、光斑) | `tools/summary.md`, `tools/compare.md`, `tools/view.md` |
| Sweep, sensitivity, tolerance (扫描、灵敏度、公差) | `tools/sweep.md`, `tools/sensitivity.md`, `tools/tolerance.md` |
| Optimize, zoom, batch studies (优化、变焦) | `tools/optimize.md`, `tools/zoom.md`, `tools/study.md` |
| MTF, field, distortion, field points, fans, image, SFR (像质、畸变) | `tools/mtf.md`, `tools/field.md`, `tools/field-points.md`, `tools/fans.md`, `tools/image.md`, `tools/sfr.md` |
| Catalog parts (选型、目录) | `tools/candidates.md` |
| Plots, report, figures, slides (作图、报告、演示) | `tools/plot.md`, `tools/report.md`, `tools/render.md`, `tools/present.md` |
| Detector measurements (测量数据) | `tools/measurements.md` |
| LCOS, DMD modulators (调制器) | `tools/modulator.md` |
| Contribute a case or tool (贡献) | `contrib/contrib-case.md`, `contrib/contrib-tool.md` |

Every command: `commands.md`. Read a page before its command. Paths are relative to this folder; without it,
`os-optics-kit skills show NAME [PAGE]` (NAME is the file stem) or `skills show commands.md`.

## Report honestly

- A target is met only when a run assessed it `MET` (`os-optics results targets RUN`, `summary RUN`). Never
  report a requirement met without a run that assesses it; a Project without targets assesses none.
- Quote values with their `value_basis` and model-scope issues. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` are not
  passes; a `PARTIAL` run did not complete.
- After an edit, earlier runs are `HISTORICAL` (`compare ... --project P.json`); rerun before citing them.
- Name the engine version, catalog release and starting-point record behind a result.

## When not to use

Mechanical CAD, electronics, purchasing or non-optical work; a textbook formula with no design to simulate.
