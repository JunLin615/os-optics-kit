---
name: render3d
description: Use local OS Render for engineering sections, ray and surface picks, matched assembly views or Studio product stills. 三维渲染、剖视图、光线选取、配准对比、产品图。
version: 0.1.0
command: os-optics-kit render3d
requires: os-optics>=0.19,<0.20; os-render
kind: tool
---

# Inspect a traced design with OS Render

## When to use

Locate a measured clip, select a surface or compare geometry at the same camera. Use Studio for an
illustration of glass and hardware. See [setup and examples](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/render3d.md).

## When not to use

For interactive viewing read `tools/view.md`. For a prescription section use
`os-optics view RUN --no-browser --snapshot DIR --section ALL`. For solid measurements
read `tools/mechanical.md`. Use Engine results for optical claims.

## Inputs

- Use a verified run and a trusted local `os-render` on PATH or pass `--renderer PATH`.
  Require permission to export all design and CAD geometry before passing `--allow-export`.
  Use a fresh output outside the run. Keep sensitive data local.
- `--style engineering` or `section` for CPU inspection. Choose `--rays viewer|chief|none` or
  `--mechanical DIR --rays checked` for a matching `mechanical check --view --allow-export`.
  Repeat `--path ID` for a subset. Update the run and checks after edits.
- Use `--style product --device auto --spp 16` for Studio. Check the reported backend and fallback.
  Choose `--preset precision|product|science` and `--denoise kit|none|optix`.
  OptiX requires explicit `--device cuda`. Check `studio_plan.denoiser` in `render.json`.
- Choose `--view path_horizontal` or `--angles 132 79 --roll -15`, `--focus PART`, `--zoom 1.5` or reuse
  `--camera-from DIR`. Repeat `--only ID` or `--hide ID` for visibility.

## Outputs

- Read `render.json` for identities, camera and settings. Join frame IDs to `objects.json`.
  Open `image` for the display result. Studio returns `product.png` for default Kit smoothing
  or `frame/rgb.png` directly for none or native OptiX. Frame picks require engineering or section. For Studio use
  `--style engineering --camera-from DIR` to inspect the same camera.
- `render3d pick DIR X Y --layer frame` uses pixel coordinates from the top left, starting at zero.
  Try `--layer paths` or `clips` on an overlay and consult the corresponding `rows.json`.
  For a unique mechanical hit, save stdout as UTF-8 JSON and run
  `mechanical pick ASSEMBLY CHECK_DIR PICK.json` to check the CAD face.

## Minimal example

After the mechanical example with narrow and open checks, compare the same path.

```sh
os-optics-kit render3d demo/run --mechanical narrow --out first --allow-export --style section --rays checked --path 'beam#0/96'
os-optics-kit render3d demo/run --mechanical open --out second --allow-export --style section --rays checked --path 'beam#0/96' --compare first
```

## Limits

Geometry uses DESIGN mm. Overlays show finite recorded segments through occluders. Compare base
frames for visual changes and read the mechanical reports for actual blocked intervals, sample counts
and fit. Display finishes, opacity, projected crossings and Studio refraction cannot establish throughput.

## Version

0.1.0 (os-optics-kit unreleased) adds local rendering, comparison and picks.
