---
name: lens-starting-point
description: Optionally retrieve and check a published lens Project or study a reference layout.
version: 0.1.1
command: none
requires: os-optics-lens; os-optics>=0.19,<0.20
kind: workflow
---

# lens-starting-point

## When to use

- For published starting points or reference layouts when `lens_guidance` is on
  or the user explicitly requests Lens. With guidance off, skip unsolicited
  suggestions, searches and use of Lens data. Leave the preference unchanged.

## When not to use

- Starting fresh, unavailable index or poor matches? Use `workflows/design-from-scratch.md`.
- A worked kit case is already close: `workflows/run-case.md`.
- You hold a .zmx, .seq or .len file: `tools/import-prescription.md`.
- Free-space paths or catalog parts: the collection holds lens prescriptions.

## Inputs

- The brief, written down first with units: band (nm), focal length (mm), f-number and its convention, image
  format or circle (mm), back-focus endpoints (mm). Mark each item a hard limit, a target with a tolerance, a
  preference or a check after retrieval, and its source (`user` or `assumed`): `workflows/lens-starting-point/brief.md`.
- `os-optics-lens` with its bundled index (`os-optics-lens info` names the snapshot). Users install the
  published os-optics-lens. Developers build os-optics-lens `main` from source (`uv build --wheel`) in an
  environment of its own; a PyPI wheel with the same version string is another collection.

## Outputs

- A short list: each candidate's outcome (`MATCH`, `UNCONFIRMED` with a reason, `DOES_NOT_MATCH`), its
  `shortfalls` and `unknowns`, and a `compare` table with `missing` cells and `comparable` rows.
- `P.json`: the exact native Project bytes; their SHA-256 equals the record's `native_project.sha256`.
- `WORK.json` and `WORK.source.json`: the editable copy and its source record (record id, revision, SHA-256,
  snapshot, provenance, brief): `workflows/lens-starting-point/start-design.md`.
- Or a filled reference-layout record: `workflows/lens-starting-point/reference-layout.md`.

## Minimal example

```
os-optics-lens fields --filter design_type=camera_lens --fact image_format.image_circle_diameter_mm
os-optics-lens search --request brief-start.json
os-optics-lens compare A B C --fields first_order.effective_focal_length_mm,aperture.entrance_pupil_f_number
os-optics-lens inspect ID
os-optics-lens project ID --out P.json
os-optics project check P.json
os-optics-kit edit WORK.json --describe
```

The same steps on the real collection, with ids and outputs: `workflows/lens-starting-point/example.md`.

## Limits

- A record is a starting point, not a design for your brief. A retrieved Project usually declares no target and
  assesses no requirement until you add the brief's targets and run it.
- Facts are missing on many records (`fields --fact` counts them); `UNCONFIRMED` is never a match. Facts carry
  conditions (wavelength, cover glass, convention): compare only `comparable: true` rows.
- Engine targets read beams at planes. Focal length, f-number, image circle and back focus are not target metrics:
  take them from `os-optics project paraxial`, the record's facts or `tools/field-points.md`, and say which.
- Keep each record's citation and license notices with anything derived from it.

## Version

0.1.1: os-optics-lens `main` neutral record ids, citations and license files.
0.1.0 (os-optics-kit 0.6.0): first version.
