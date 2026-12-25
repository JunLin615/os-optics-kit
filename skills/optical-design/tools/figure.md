---
name: figure
description: Draw editable optical sections from recorded rays, reuse labels after recalculating a design, or export registered transparent layers for a video. 论文光路图、镜头截面、局部放大、分层出图。
version: 0.1.0
command: os-optics-kit figure
requires: os-optics>=0.19,<0.20; os-optics-kit[render] for SVG and PNG
kind: tool
---

# figure

## When to use

For a paper figure, an enlarged detail, matched sections of a cylindrical lens, a diagram for an article
or registered plates for a video. Prefer the current saved run. For interactive work, open **Figure** on a
computed result in `os-optics-kit view`. Moving labels changes only the drawing.

## When not to use

Use `tools/render.md` for a perspective 3D shot and `tools/plot.md` for quantitative plots.
A design change belongs in `tools/edit.md` and needs a fresh run.

## Inputs

```text
os-optics-kit figure SOURCE [SOURCE ...] --out DIR [--evaluate] [--configuration ID] [--section-index N]
  [--preset paper|article|video|all] [--format svg|png|both|html] [--editor] [--language en|zh-CN]
  [--plane auto|XY|XZ|YZ|UV|paired] [--wavelength-nm NM|all] [--fields all|three|five]
  [--detail MEMBER|waist] [--magnification 2|4|8|16|32|64|128]
  [--width-mm 90|180] [--dpi 300|600] [--stroke-percent N] [--font-percent N] [--arrows] [--labels auto|numbers|ids|off]
  [--mono] [--transparent] [--no-pupils] [--no-scale] [--no-annotations]
  [--layout FILE] [--lock-frame] [--layers] [--browser PATH]
```

Use a run directory, a Viewer scene, an `opensci.optical_section` 1.0 JSON file or a wrapper with `sections`.
Select one section by zero-based index if needed. A Project requires explicit `--evaluate` in temporary storage.
SVG and PNG require Chromium and the `render` extra. Choose a new or empty directory.

## Outputs

Read `manifest.json` for source digests, relative output files, dimensions, matched labels, overlap warnings,
the number of displayed ray groups and `omitted` parts (bare markers, planes no drawn ray reaches).
A paper defaults to 180 mm and 600 dpi. Articles are 1200 or 2400 px
wide. Video uses transparent 1920 × 1080 or 3840 × 2160 artwork. `--layers` adds the nonempty optics,
rays and labels plates in the same frame.

Reuse `paper.layout.json` with a new result to bind names and positions by element, member and section.
`--lock-frame` stores physical bounds. An incompatible frame is refused. `--editor` includes the source
geometry and rays in a local HTML file. Share the rendered assets when that data should remain private.
`--format html` only packages an editor and reports `rendered: false`. Exit 0 means written, 4 means refused.

## Minimal example

```sh
os-optics-kit figure RUN --out paper-fig --editor --width-mm 90
os-optics-kit figure NEXT_RUN --layout paper-fig/paper.layout.json --out revised
os-optics-kit figure RUN --preset video --layers --lock-frame --out plates
```

## Limits

An oblique coplanar path uses UV. A paired view requires two compatible orthogonal cuts. `waist` follows an intersection of traced marginal
samples. The crossing sets the crop centre. Use the calculated metrics for performance claims.
When a section lacks wavelengths or a declared chief ray, preserve its available samples. A nonplanar
system cannot be shown as one planar cut. Do not invent paths or shift the optics to make it fit; use `tools/render.md`.
An XY bench is seen from +Z. A layout saved from below keeps names and frame, not label positions.

## Version

0.1.0 adds local section editing and batch output.
