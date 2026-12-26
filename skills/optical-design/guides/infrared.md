---
name: infrared
description: Design or review an infrared lens or thermal imager (MWIR/LWIR) — 红外镜头设计、中波红外、长波红外、热成像、冷光阑、材料通光预算. Layout, cold stop, materials, throughput, thermal focus or a supplied prescription.
version: 0.1.0
command: none
requires: os-optics>=0.19,<0.20
kind: guide
---

# infrared

## When to use

- A new infrared imaging layout, a trade study or the review of an existing MWIR or LWIR lens.
- For a narrow question, open its page directly (table below).

## When not to use

- A visible-band imaging task: `workflows/lens-starting-point.md`.
- Converting a sequential prescription: `tools/import-prescription.md`.

## Inputs

Read the wavelength band, the detector and its interface drawing, field, package length, temperatures and the
customer's priorities. Identify which requirements have thresholds. For an existing lens use its prescription,
interfaces and allowed adjustments.

## Outputs

For a new cooled layout consider a relay with a real intermediate image early. A direct layout, with the cold stop
as the aperture stop, saves length and surfaces when its pupil and field meet the interface; the case
`cooled-mwir-imager` is one (`os-optics-kit cases show cooled-mwir-imager`). Start with air-spaced singlets. A
qualified bonded group may better meet packaging or assembly needs. Preserve documented construction in a review.

Explain what each element or group contributes. Check whether an existing surface can carry more correction before
adding glass. Share the correction or add an element when edge thickness, fabrication or alignment margins justify
it. Give the reason for the chosen layout and one consequence worth checking.

Rank MTF alongside throughput, pupil matching and focus stability according to the imaging task. Evaluate an
explicit MTF requirement at its specified frequency, field, band and operating state.

| Question | Page |
| --- | --- |
| Cooled detector, pupil or relay | `guides/infrared/cold-stop.md` |
| Material grade, air gaps or bonding | `guides/infrared/materials.md` |
| Select or skip throughput evidence | `guides/infrared/budget.md` |
| Focus versus temperature, permitted refocus | `guides/infrared/thermal-focus.md` |
| Review a supplied lens, surface or imaging requirement | `guides/infrared/prescription.md` |

## Minimal example

```sh
os-optics-kit skills show infrared cold-stop.md
os-optics-kit cases copy cooled-mwir-imager --dest .
```

## Limits

State the computed observable, assumptions and open quantities. Distinguish a design preference from a
requirement on this lens. For a production-yield question use `tools/tolerance.md` with its distributions and
compensators.

## Version

0.1.0 (os-optics-kit 0.10.0): MWIR and LWIR design guidance with five task pages.
