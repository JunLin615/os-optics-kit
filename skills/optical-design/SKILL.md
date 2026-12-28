---
name: optical-design
description: Optical design and optical simulation. Use for lens design from scratch, optical layout, optical path design, ray tracing, beam expanders, Gaussian beams, imaging and MTF, tolerance, sensitivity, optimization, zoom, catalog parts, lens starting points and prescriptions (.zmx, .seq), CAD (STEP, STL), spatial light modulators (SLM, LCOS, DMD), plots and reports. 中文：镜头设计、从零设计、光学设计、光路设计、光路仿真、光学仿真、初始结构、扩束、MTF、公差、优化、CAD 导入、空间光调制器、数字微镜。
license: MIT
compatibility: Python 3.11+, os-optics>=0.19,<0.20, os-optics-kit. Optional os-optics-lens (retrieval), os-optics-lc (LCOS cell physics).
---

# optical-design

Use `os-optics` for physics. Never write a ray tracer. Skip non-optical tasks.

## Start here

1. Run `os-optics doctor`, `os-optics capabilities`, `os-optics-kit --help`, `os-optics-kit mode` (`tools/mode.md`).
   Follow `farema.effective` and `lens_guidance` (Lens defaults on). Pass both to helpers.
   With Lens off, never suggest, search or use Lens data unless explicitly requested. Honor one-off requests without saving.
   Use supplied Projects or prescriptions as requested.
2. Read `workflows/delivery-depth.md`. Fix units (nm, W, mm), IDs and target bounds. Record assumptions.
3. Check `os-optics-kit materials` even offline (`tools/materials.md`, `guides/project-schema.md`).
4. Run `os-optics project check P.json`, `project run P.json --out-dir RUN`, `os-optics-kit summary RUN`,
   edit by ID, rerun or study. Mark milestones.
5. Follow `guides/context-budget.md`.

## Route by task

| Task | Read |
| --- | --- |
| Worked case, beam expander (案例、光学设计、光路设计、扩束) | `workflows/run-case.md` |
| Lens design from scratch, imaging brief or no match (镜头设计、从零设计) | `workflows/design-from-scratch.md` |
| Optional Lens (on or requested), published prescription as starting point (初始结构) | `workflows/lens-starting-point.md` |
| Import .zmx, .seq, .len, camera JSON (导入) | `tools/import-prescription.md` |
| CAD, STEP, STL, mounts (镜架) | `tools/cad.md` |
| Barrel (镜筒) | `tools/barrel.md` |
| Edit by ID, units (修改) | `tools/edit.md` |
| Run, ray tracing, spot, 3D view (光路仿真、光线追迹、光斑) | `tools/summary.md`, `tools/compare.md`, `tools/view.md` |
| Sweep, sensitivity, tolerance (扫描、灵敏度、公差) | `tools/sweep.md`, `tools/sensitivity.md`, `tools/tolerance.md` |
| Optimize, zoom, studies (优化、变焦) | `tools/optimize.md`, `tools/zoom.md`, `tools/study.md` |
| History, solutions, branches, roll back (设计树、分支) | `workflows/design-tree.md` |
| Long tasks, team, review, learning (长任务、团队) | `workflows/design-team.md` |
| MTF, field, distortion, fans, image, SFR (像质、畸变) | `tools/mtf.md`, `tools/field.md`, `tools/field-points.md`, `tools/fans.md`, `tools/image.md`, `tools/sfr.md` |
| Catalog parts (选型、目录) | `tools/candidates.md` |
| Plots, figures, report, slides (作图、报告、演示) | `tools/figure.md`, `tools/plot.md`, `tools/report.md`, `tools/render.md`, `tools/present.md` |
| Detector measurements (测量数据) | `tools/measurements.md` |
| SLM, LCOS, DMD (空间光调制器) | `tools/modulator.md`, `tools/modulator/lcos-dmd.md` |
| Contribute a case or tool (贡献) | `contrib/contrib-case.md`, `contrib/contrib-tool.md` |

Read pages here via `commands.md` or `os-optics-kit skills show NAME` before use.

## Report honestly

- Only a run can assess a target as `MET` (`summary RUN`). No targets means none assessed.
- Quote values with `value_basis` and model-scope issues. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and
  `PARTIAL` are not passes.
- Edits make prior runs `HISTORICAL`. Rerun before citing.
- Name the engine version, catalog release and starting point.
