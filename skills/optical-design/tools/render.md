---
name: render
description: Render presentation-grade 3D figures with camera angles, roll, element framing and a manifest. Needs Chrome or Chromium; case images and plain system views come from the engine without a browser.
version: 0.2.0
command: os-optics-kit render
requires: os-optics>=0.19,<0.20; os-optics-kit[render]
kind: tool
---

# render

## When to use

- Presentation-grade 3D figures: camera poses with roll, element close-ups, cutaways.

## When not to use

- Case images and system views: the engine needs no browser and no `render` extra.
  `os-optics view RUN --no-browser --snapshot DIR --views iso` (also `--camera AZ,EL`, `--focus element:ID`,
  `--background transparent`); `--section ALL` for a lens section; in a kit checkout `os-optics-kit cases images NAME`.

## Inputs

```text
os-optics-kit render RUN --out DIR [--camera AZ,EL[,ROLL]]...
  [--shots FILE] [--name NAME] [--focus optics|scene|element:ID]
  [--size WxH] [--background studio|transparent|#rrggbb]
  [--axis X,Y,Z] [--up-axis X,Y,Z] [--labels] [--label-px N] [--edges] [--beams]
  [--hide ID]... [--cut ID]...
  [--browser PATH] [--timeout-s 20] [--html-only] [--overwrite]
```

PNG capture needs `python -m pip install "os-optics-kit[render]"` and Chrome or Chromium (on Windows, else Edge).
`--html-only` writes pages without a browser check or PNGs.

`AZ` is the angle from the optical axis to the target-to-eye direction: 0 axial, 90 side-on.
`EL` is elevation towards world up, projected perpendicular to the axis; positive is up cross axis.
Use `0 <= AZ <= 180`, `|EL| <= min(AZ,180-AZ)`, `|EL| < 90`, finite degrees. At zero roll, screen up points
towards projected up; `ROLL` turns it about the target-to-eye direction (right-hand rule). For an axis
along Z set `--up-axis`.

A closed barrel hides its lenses: `--cut BARREL` opens it along the axis on the camera side, `--hide BARREL` leaves it out;
both take any part ID. Labels are 2.2% of the image height unless `--label-px` is set.

`--focus optics` (default) hides sources, receivers, mounts; `element:ID` frames one. `--shots` is a JSON list of
`{name, azimuth_deg, elevation_deg, roll_deg}` (elevation, roll default 0). `--name` needs one `--camera`,
no `--shots`. Names: a letter or digit, then letters, digits, `_`, `-`, at most 64,
unique ignoring case. Existing outputs need `--overwrite`.

## Outputs

Compact JSON on stdout and `shots.json` in `--out`; each shot has HTML and, on capture, a PNG.
Shot status is `captured`, `html_only` or `failed`. `requested_camera` is the intended pose,
`applied_camera` the measured one (null unless captured); `box_min`, `box_max`, `image_px` give framing and size.

Exit 0: written. 1: capture failed (`FAIL`). 2: unresolved axis or focus
(`CAMERA_UNDEFINED`, `FOCUS_UNKNOWN`, `PART_UNKNOWN`, `FRAMING_EMPTY`). 4: refused input or missing dependency. Errors
are JSON on stderr. `OUTPUT_EXISTS`: use `--overwrite`. `FOCUS_UNKNOWN`,
`PART_UNKNOWN`: see `available`. `CAPTURE_TIMEOUT`: open the HTML or raise `--timeout-s`.

## Minimal example

```sh
os-optics-kit render RUN --out figures --camera 55,22 --camera 86,8 --background transparent
os-optics-kit render RUN --out closeup --camera 55,22,45 --focus element:LENS --labels
```

## Limits

Uses the os-optics viewer's camera hook: `PAGE_UNEXPECTED` without it, `CAMERA_APPLY_FAILED`
when it fails. Failed captures record no PNG; with `--overwrite` the old PNG stays.

## Version

0.2.0 (os-optics-kit 0.4.0): routes case images and system views to the engine.
0.1.0 (os-optics-kit 0.2.0): first version, verified with os-optics 0.13.0.
