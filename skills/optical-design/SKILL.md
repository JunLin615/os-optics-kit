---
name: optical-design
description: Optical and lens design and simulation on this device with the os-optics engine and the os-optics-kit CLI. Use for lens design, optical design, optical layout or optical path design, ray tracing, optical simulation, beam expanders, Gaussian beams, imaging and MTF, tolerance, sensitivity, optimization, zoom, catalog parts, lens starting points and prescriptions (.zmx, .seq), CAD (STEP, STL), spatial light modulators (SLM, LCOS, DMD), plots and reports. 中文：镜头设计、光学设计、光路设计、光路仿真、光学仿真、初始结构、扩束、MTF、公差、优化、CAD 导入、空间光调制器、数字微镜。
license: MIT
compatibility: Python 3.11+; os-optics>=0.17,<0.18 with os-optics-kit; os-optics-lens for lens starting points; os-optics-lc only for optional LCOS cell physics.
---

# optical-design

The `os-optics` engine computes; `os-optics-kit` edits, studies, analyses and presents. Never write a ray
tracer. Not for non-optical work or a formula with nothing to run.

## Start here

1. Check: `os-optics doctor`, `os-optics capabilities`, `os-optics-kit --help`, `os-optics-kit mode` (`tools/mode.md`).
2. Fix units (nm, W, mm), IDs and the user's target bounds; record every assumption.
3. Start from a kit case, a lens starting point, an imported prescription or
   `os-optics project example`.
4. Loop: `os-optics project check P.json`, `project run P.json --out-dir RUN`, `os-optics-kit summary RUN`,
   edit by ID, rerun or study; mark milestones.
5. Keep output small: `guides/context-budget.md`.

## Route by task

| Task | Read |
| --- | --- |
| Worked design: beam expander, focusing, imaging, polarization (光学设计、光路设计、扩束、案例) | `workflows/run-case.md` |
| Lens design: a published prescription as starting point (镜头设计、初始结构) | `workflows/lens-starting-point.md` |
| Import .zmx, .seq, .len (导入) | `tools/import-prescription.md` |
| CAD parts: STEP, STL, mounts (镜架) | `tools/cad.md` |
| IDs, units, edit by ID (修改) | `tools/edit.md` |
| Run, ray tracing, spot, compare, 3D view (光路仿真、光线追迹、光斑) | `tools/summary.md`, `tools/compare.md`, `tools/view.md` |
| Sweep, sensitivity, tolerance (扫描、灵敏度、公差) | `tools/sweep.md`, `tools/sensitivity.md`, `tools/tolerance.md` |
| Optimize, zoom, batch studies (优化、变焦) | `tools/optimize.md`, `tools/zoom.md`, `tools/study.md` |
| Requirement, solutions, branches, history, roll back (需求、方案、设计树) | `workflows/design-tree.md` |
| Long design: team, review, learn (长任务、团队) | `workflows/design-team.md` |
| MTF, field, distortion, fans, image, SFR (像质、畸变) | `tools/mtf.md`, `tools/field.md`, `tools/field-points.md`, `tools/fans.md`, `tools/image.md`, `tools/sfr.md` |
| Catalog parts (选型、目录) | `tools/candidates.md` |
| Plots, report, slides (作图、报告、演示) | `tools/plot.md`, `tools/report.md`, `tools/render.md`, `tools/present.md` |
| Detector measurements (测量数据) | `tools/measurements.md` |
| SLM, LCOS, DMD (空间光调制器) | `tools/modulator.md`; LC cell physics: `tools/modulator/lcos-dmd.md` |
| Contribute a case or tool (贡献) | `contrib/contrib-case.md`, `contrib/contrib-tool.md` |

All commands: `commands.md`; read a page before its command. Paths are relative to this folder, else
`os-optics-kit skills show NAME [PAGE]`.

## Report honestly

- A target is met only when a run assessed it `MET` (`os-optics results targets RUN`, `summary RUN`); a Project
  without targets assesses none.
- Quote values with `value_basis` and model-scope issues. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and
  `PARTIAL` are not passes.
- After an edit, earlier runs are `HISTORICAL` (`tools/compare.md`): rerun before citing.
- Name the engine version, catalog release and starting-point record behind a result.
