---
name: optical-design
description: Optical design, optical simulation, lens design from scratch, optical layout, optical path design, ray tracing, beam expander, Gaussian beam, imaging, MTF, tolerance, sensitivity, optimization, zoom, catalog parts, optomechanical assembly, receivers, breadboards, OS Mech, OS Render, lens starting points, prescriptions (.zmx, .seq), CAD (STEP, STL), spatial light modulators (SLM, LCOS, DMD), plots, reports. 中文：镜头设计、从零设计、光学设计、光路设计、光路仿真、光学仿真、初始结构、扩束、MTF、公差、优化、CAD 导入、光机装配、面包板、观察屏、挡光、装配干涉、三维渲染、空间光调制器、数字微镜。
license: MIT
compatibility: Python 3.11+, os-optics>=0.19,<0.20, os-optics-kit. Optional os-optics-lens, os-optics-lc, os-mech, os-render.
---

# optical-design

Optics only. Physics via `os-optics`. Never write a tracer.

1. `os-optics doctor`, `os-optics capabilities`, `os-optics-kit --help`, `os-optics-kit mode` (`tools/mode.md`).
   Follow `farema.effective` and `lens_guidance` (Lens defaults on). Pass both to helpers.
   With Lens off, never suggest, search or use Lens data unless explicitly requested. Don't save one-offs.
   Use supplied Projects or prescriptions.
2. Read `workflows/delivery-depth.md`. Fix units (nm, W, mm), IDs and target bounds. Record assumptions.
3. Run `os-optics-kit materials` even offline (`tools/materials.md` `guides/project-schema.md`).
4. `os-optics project check P.json`, `project run P.json --out-dir RUN`, `os-optics-kit summary RUN`.
   Edit by ID, rerun. Mark milestones.
5. Follow `guides/context-budget.md`.

## Route by task

| Task | Read |
| --- | --- |
| Worked case, beam expander (案例、光学设计、光路设计、扩束) | `workflows/run-case.md` |
| Lens design from scratch, imaging brief or no match (镜头设计、从零设计) | `workflows/design-from-scratch.md` |
| Optional Lens (on or requested), prescription starting point (初始结构) | `workflows/lens-starting-point.md` |
| Import .zmx, .seq, .len, camera JSON (导入) | `tools/import-prescription.md` |
| Optomechanical assembly, receivers, breadboards (光机装配、面包板、观察屏) | `guides/optomechanical-assembly.md` |
| OS Mech, clips, fit (挡光、装配干涉) | `tools/mechanical.md` |
| CAD, STEP, STL, mounts (镜架) | `tools/cad.md` |
| Barrel (镜筒) | `tools/barrel.md` |
| Edit by ID (修改) | `tools/edit.md` |
| Ray tracing, spot, 3D view (光路仿真、光线追迹、光斑) | `tools/summary.md` `tools/compare.md` `tools/view.md` |
| Sweep, sensitivity, tolerance (扫描、灵敏度、公差) | `tools/sweep.md` `tools/sensitivity.md` `tools/tolerance.md` |
| Optimize, zoom, studies (优化、变焦) | `tools/optimize.md` `tools/zoom.md` `tools/study.md` |
| History, branches, roll back (设计树、分支) | `workflows/design-tree.md` |
| Long tasks, team, review, learn (长任务、团队) | `workflows/design-team.md` |
| MTF, field, distortion, fans, image, SFR (像质、畸变) | `tools/mtf.md` `tools/field.md` `tools/field-points.md` `tools/fans.md` `tools/image.md` `tools/sfr.md` |
| Catalog parts (选型、目录) | `tools/candidates.md` |
| Plots, report, slides, 3D (作图、报告、演示、渲染) | `tools/figure.md` `tools/plot.md` `tools/report.md` `tools/render.md` `tools/render3d.md` `tools/present.md` |
| Detector measurements (测量数据) | `tools/measurements.md` |
| SLM, LCOS, DMD (空间光调制器) | `tools/modulator.md` `tools/modulator/lcos-dmd.md` |
| Contribute (贡献) | `contrib/contrib-case.md`, `contrib/contrib-tool.md` |

`commands.md` or `os-optics-kit skills show NAME`.

## Report honestly

- Report `MET` only from `summary RUN`. No targets, none assessed.
- Include `value_basis` and model-scope issues. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and
  `PARTIAL` are not passes.
- Edits make runs `HISTORICAL`. Rerun before citing.
- Name engine version, catalog release and start.
