---
name: cad
description: Import STEP, IGES or STL parts into a native Project or a bench (optics as exact surfaces with a named glass, mechanics as opaque facets); export a Project's lenses as STEP solids with toleranced ISO 10110 drawings (PDF, DXF).
version: 0.2.0
command: os-optics-kit cad
requires: os-optics>=0.19,<0.20
kind: tool
---

# cad

## When to use

- A vendor CAD file (`.step`/`.stp`, `.iges`/`.igs`, `.stl`) of a lens, mirror, prism or mount to trace with the
  engine: a lens with its mount, or a mount that clips or blocks a beam on an existing bench.
- `inspect` first: unit, bodies (`B1`...), faces (`F1`...), the optic they make.
- The user wants lens parts made: `cad export P.json --lens L1 --out DIR`, `cad spec` (its spec file); read
  `tools/cad/export.md`.

## When not to use

- A vendor prescription (`.zmx`, `.seq`, `.len`) exists: `tools/import-prescription.md` is the designed optic; compare
  it with the CAD import when they may disagree.
- Free-form or aspheric faces: refused (`OPTIC_NOT_ANALYTIC`) unless `--fit-aspheres` (stated as fitted).

## Inputs

- `cad inspect FILE [--report R.json]`; STL states no unit: `--units mm|cm|m|um|in` (default mm, stated as assumed).
- `cad import FILE --out P.json`: optional `--into BENCH.json` (copy of a Project plus the parts),
  `--position X,Y,Z`, `--quaternion W,X,Y,Z` (pose of the CAD frame), `--name PREFIX`.
- Roles: `--role` (all) or `--body B2=ROLE`: `auto`, `lens`, `window`, `prism`, `mirror`, `mechanical`, `ignore`.
- Glass: never read from CAD. `--material N-BK7` (all optics) or `--material B2=H-K9L` (catalog name or material
  JSON). A recognized optic without one is refused `MATERIAL_REQUIRED`.
- Mirror face: `--reflect B1=F3` when the body has more than one candidate (`MIRROR_FACE_REQUIRED`).
- `--axis-direction X,Y,Z`: light direction in the CAD frame (orders the surfaces).
- Mechanics: `--deflection MM` (STEP/IGES, default 0.05); STL needs `--chord-deviation MM` or `--facets exact`.

## Outputs

- `IMPORTED` (exit 0) writes the Project and `<stem>.cad-report.json`; `INCOMPLETE` (exit 2) writes the parts that
  imported and lists the others in `not_imported` with codes (`OPEN_SHELL`, `OPTIC_NOT_ANALYTIC`, ...).
- Exit 4, nothing written: `MATERIAL_REQUIRED`, `ROLE_REQUIRED` (flat body: `--body B3=window|mechanical`),
  `BODY_NOT_FOUND`/`BINDING_UNUSED` (a binding not used as given), `ENGINE_FACET_BODIES_REQUIRED`, `OUTPUT_EXISTS`.
- Standalone with a lens: a probe source and a plane at its back focus (`--no-probe` omits them).
- Report: per element its surfaces with `basis` (`ANALYTIC`, `RECOGNIZED` from a B-spline with its deviation,
  `FITTED`), apertures (whole face); mechanics: triangles, `max_chord_deviation_mm`.

## Minimal example

```sh
os-optics-kit cad inspect lens.step
os-optics-kit cad import lens.step --material N-BK7 --out lens.json
os-optics project run lens.json --out-dir run
os-optics-kit cad import mount.step --into bench.json --position 0,0,40 --out bench-mount.json
```

## Limits

- Exact optics: planes, spheres, cylinders, cones (axicons), tori (toroidal lenses, mirrors); cemented groups lose
  the cement layer. Outlines: circles or rectangles on the axis (D-cut, polygonal, off-axis, holed optics refused).
- Mechanics absorb on every face; apertures are what the CAD solid leaves open.
- A CAD radius may differ from the vendor prescription: check it.
- STEP and IGES need the `cadquery-ocp-novtk` wheel (installed with the kit where one exists).

## Version

0.2.0 adds `cad export` (lens STEP solids and drawings). 0.1.0 adds CAD import.
