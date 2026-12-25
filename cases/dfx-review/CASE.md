---
name: dfx-review
title: A condenser that meets its target and is hard to make
summary: A two-lens 633 nm condenser meets its spot target, but its glass is a poor candidate for manufacture and assembly. dfx check, run by hand, lists the sharp edge, the thin meniscus, the wide clear aperture, the ring that covers it and the coating angles, and rejects a spacer that is 0.2 mm too short.
class: lens
domain: gaussian-beam
provenance: self-built
publication: own-work
engine: 0.19.0
catalog: none
project: project.json
tools: dfx
tags: manufacturability, requirement-check, focusing
license: MIT
---

## What it shows

L1 is a strong biconvex N-BK7 lens and L2 a thin F2 meniscus 0.1 mm behind it. The spot target is met, so no optical
result warns about the glass. The defects are deliberate: L1 comes to a sharp edge and is clear almost to its rim, L2
is 1.2 mm thick at its centre, and the coating is stated for 0° to 15°. `os-optics-kit dfx check` finds them. It
is a separate, explicit step: `cases verify` checks the optical target only.

## Run

```bash
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit dfx check run --requirements data/requirements.json --out dfx
os-optics-kit dfx check data/short-spacer.json --family dfa --out dfx-spacer
```

## Targets

| Target | Metric | Plane | Bound | Verified |
| --- | --- | --- | --- | --- |
| `spot_rms` | `spot_rms_mm` | `focus` | ≤ 0.02 mm | 0.00892 mm, MET |

## Baseline

os-optics 0.19.0, no catalog: `spot_rms` MET (`expected.json`). The run status is OUT_OF_MODEL_SCOPE, because the
Gaussian beam model does not describe this aberrated focus. The target reads the traced pupil rays.
`dfx check` with `public-screening` 2026.12.2: DFM WARNING with ten advisory rows. The short spacer: DFA FAIL.

## Files

- `project.json`: the condenser; `expected.json`: its verified target.
- `data/requirements.json`: the 19 mm opening of the retaining rings.
- `data/short-spacer.json`: the same design with L2 0.2 mm closer. The Engine refuses to run it.
- `README.md`, `README.zh-CN.md`: the illustrated pages; `images.json` records `images/iso.png` and
  `images/section.png` (`os-optics-kit cases images dfx-review`).
