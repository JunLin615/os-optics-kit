---
name: infrared-design
description: Design or review an infrared lens or thermal imager (MWIR/LWIR, mid-wave or long-wave infrared). 红外镜头设计、中波红外、长波红外、热成像、冷光阑、材料通光预算。Use for layout, material choice, throughput, thermal focus or a supplied prescription.
version: 0.1.0
command: none
requires: os-optics>=0.15,<0.16
kind: guide
---

# infrared-design

## When to use

Start here for a new infrared imaging layout, a trade study or the review of an existing lens. For a narrow question, open the relevant page directly.

## When not to use

For a visible-light imaging task use the relevant imaging or design tool. To convert a sequential prescription use `os-optics-kit skills show import-prescription`.

## Inputs

Read the wavelength band, detector and its interface, field, package length, temperatures and the customer's priorities. Identify which requirements have thresholds. For an existing lens use its prescription, interfaces and allowed adjustments.

## Outputs

For a new layout consider a relay with a real intermediate image early, especially for a cooled detector. A direct layout can save length and surfaces when its pupils and field meet the interface. Start with air-spaced singlets. A qualified bonded group may better meet packaging or assembly needs. Preserve documented construction in a review.

Explain what each element or group contributes. Ask whether an existing surface can carry more correction before adding glass. Share the correction or add an element when edge thickness, fabrication or alignment margins justify it. Give the reason for the chosen layout and one consequence worth checking.

Rank MTF alongside throughput, pupil matching and focus stability according to the imaging task. Evaluate an explicit MTF requirement at its specified frequency, field, band and operating state. Its review priority alone says nothing about sensitivity to errors.

| Question | Page |
| --- | --- |
| Cooled detector, pupil or relay | `cold-stop.md` |
| Material grade, air gaps or bonding | `materials.md` |
| Select or skip throughput evidence | `budget.md` |
| Focus versus temperature, permitted refocus | `thermal-focus.md` |
| Review a supplied lens, surface or imaging requirement | `prescription.md` |

## Minimal example

```sh
os-optics-kit skills show infrared-design cold-stop.md
os-optics-kit skills show infrared-design budget.md
```

## Limits

State the computed observable, assumptions and open quantities. Distinguish a design preference from a requirement on this lens. For a production-yield question, use the tolerance workflow with its distributions and compensators.

## Version

0.1.0 adds MWIR and LWIR design guidance and five task pages.
