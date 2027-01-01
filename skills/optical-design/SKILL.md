---
name: optical-design
description: Optical design, optical simulation, lens design from scratch, optical layout, optical path design, ray tracing, beam expander, Gaussian beam, mirror arrays, aerial imaging, MTF, tolerance, sensitivity, optimization, zoom, catalog parts, optomechanical assembly, receivers, breadboards, OS Mech, OS Render, starting points, prescriptions, CAD, spatial light modulators (SLM, LCOS, DMD). 中文：镜头设计、从零设计、光学设计、光路设计、光路仿真、光学仿真、初始结构、扩束、镜阵列、空中成像、负折射、杂散光、MTF、公差、优化、CAD 导入、光机装配、面包板、观察屏、挡光、装配干涉、三维渲染、空间光调制器、数字微镜。
license: MIT
compatibility: Python 3.11+, os-optics>=0.19,<0.20, os-optics-kit. Optional os-optics-lens, os-optics-lc, os-mech, os-render.
---

# optical-design

Optics only. Physics via `os-optics`. Never write a tracer.
Seek inputs only in the workspace or user-given paths. Never list env vars. Note missing files and proceed.

1. `os-optics doctor`, `os-optics capabilities`, `os-optics-kit --help`, `os-optics-kit mode` (`tools/mode.md`).
   Relay and follow `farema.effective`, `lens_guidance`. With Lens off, suggest, search or use it only if asked.
   Use given designs. Don't save one-offs.
2. `workflows/delivery-depth.md` and `guides/context-budget.md`. Give assumptions, IDs, units.
3. Even offline, use `os-optics-kit materials` (`tools/materials.md` `guides/project-schema.md`).
4. Pick checks. Full runs use `os-optics project check P.json`, `project run P.json --out-dir RUN`,
   `os-optics-kit summary RUN`. Edit by ID.

## Route by task

| Task | Read |
| --- | --- |
| Finite emitters, mirror arrays, off-axis images (镜阵列、负折射、空中成像、残像、杂散光) | `tools/observe.md` |
| Worked case, beam expander (案例、光学设计、光路设计、扩束) | `workflows/run-case.md` |
| Lens design from scratch, imaging brief or no match (镜头设计、从零设计) | `workflows/design-from-scratch.md` |
| Optional Lens (on or requested), prescription starting point (初始结构) | `workflows/lens-starting-point.md` |
| Import .zmx .seq .len camera JSON (导入) | `tools/import-prescription.md` |
| Optomechanical assembly, receivers, breadboards (光机装配、面包板、观察屏) | `guides/optomechanical-assembly.md` |
| OS Mech, clips, fit (挡光、装配干涉) | `tools/mechanical.md` |
| CAD, STEP, STL, mounts (镜架) | `tools/cad.md` |
| Barrel (镜筒) | `tools/barrel.md` |
| Edit (修改) | `tools/edit.md` |
| Ray tracing, spot, 3D view (光路仿真、光线追迹、光斑) | `tools/summary.md` `tools/compare.md` `tools/view.md` |
| Sweep, sensitivity, tolerance (扫描、灵敏度、公差) | `tools/sweep.md` `tools/sensitivity.md` `tools/tolerance.md` |
| Optimize, zoom, studies (优化、变焦) | `tools/optimize.md` `tools/zoom.md` `tools/study.md` |
| History, branches, roll back (设计树、分支) | `workflows/design-tree.md` |
| Long tasks, team, review, learn (长任务、团队) | `workflows/design-team.md` |
| MTF, field, distortion, fans, image, SFR (像质、畸变) | `tools/mtf.md` `tools/field.md` `tools/field-points.md` `tools/fans.md` `tools/image.md` `tools/sfr.md` |
| Catalog parts (选型、目录) | `tools/candidates.md` |
| Plots, report, slides, 3D (作图、报告、演示、渲染) | `tools/figure.md` `tools/plot.md` `tools/report.md` `tools/render.md` `tools/render3d.md` `tools/present.md` |
| Measurements (测量数据) | `tools/measurements.md` |
| SLM, LCOS, DMD (空间光调制器) | `tools/modulator.md` `tools/modulator/lcos-dmd.md` |
| Contribute (贡献) | `contrib/contrib-case.md`, `contrib/contrib-tool.md` |

`commands.md` · `os-optics-kit skills show NAME`

## Report honestly

- `MET` only from `summary RUN` with targets.
- Give `value_basis` and model limits. `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and
  `PARTIAL` are not passes.
- After edits rerun `HISTORICAL` results.
- Name engine, catalog and start.
