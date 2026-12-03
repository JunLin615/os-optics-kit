# Charge +5 vortex on a generic LCOS phase modulator

[简体中文](README.zh-CN.md) · [Agent case sheet](CASE.md)

A 532 nm Gaussian beam (1 mW, waist radius 0.5 mm on the device, normal incidence) meets a generic reflective LCOS
phase modulator: 1920 × 1200 pixels at 8 µm pitch, fill factor 0.9555, a linear 2π phase response over 256 drive
levels and no stated reflectance. The device is the kit profile `lcos-phase-1920x1200-8um`, placed with
`os-optics-kit modulator place`, and it shows the charge +5 vortex `5·atan2(y, x)` as drive levels. The pattern file
`slm-vortex.npy` is not committed: `patterns.json` holds its recipe, and `project.json` binds its SHA-256.

![3D view: the source LASER, the modulator SLM facing it and the plane OUT behind the source](images/iso.png)

The engine's modulator analysis puts an ideal f = 100 mm lens behind the device and returns the back-focal-plane
field. The vortex turns the focused spot into a ring; `check_vortex.py` checks its diameter against an independent
Hankel integral of the continuous Gaussian vortex `exp(−r²/w²)·exp(ilφ)`, which ignores the pixels and the device
edge.

![Back-focal-plane irradiance of the charge +5 vortex with the Hankel reference ring](images/focal-ring.png)

## Run it

```bash
os-optics-kit cases copy slm-vortex-fourier --dest .
cd slm-vortex-fourier
os-optics-kit cases patterns slm-vortex-fourier --dest .
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
python check_vortex.py check --out checks
```

## What the checks show

| Check | Engine | Reference | Outcome |
| --- | --- | --- | --- |
| Ring diameter, l = +5, f = 100 mm | 183.49 µm | Hankel 183.56 µm (−0.04 %) | within 1 % |
| Phase winding around the ring | +5.0 | +5 | equal |
| Reversed vortex (l = −5) | −5.0, same ring | −5 | equal |
| 8-pixel blaze, rising along +X | +0.830 mm | λf/P = +0.831 mm | within one 5 µm focal sample |
| 8-pixel blaze, falling along +X | −0.830 mm | −0.831 mm | other side, within one sample |
| The 1920 × 1080 device of the historical run | 183.49 µm | 183.56 µm | same ring, distinct device |
| Rerun of `run/project.json` | identical hashes | — | equal |
| Switch to synthetic product `OS-OPT-TEST-SLM-1920X1200-8UM` | identical field and power budget | — | provenance names the product |

The ring diameter is the distance between the two irradiance peaks on the u axis of the focal line. The
1920 × 1080 device has the same pitch and the beam fills only its centre, so the ring is the same; the case keeps it
as a separate profile rather than relabelling the 1920 × 1200 device.

## Results

| Target | Value | Bound | Assessment |
| --- | --- | --- | --- |
| `reflected_direction_u` | 0 | ± 0.001 | MET |
| `reflected_direction_v` | 0 | ± 0.001 | MET |
| `reflected_power` | bounded, ≤ 0.9555 mW | 0.9–1 mW | INDETERMINATE |

The power target is INDETERMINATE by design, for two reasons. The ray trace states the power of the beam it follows
from the device only as an upper bound, 0.9555 mW (the fill factor times the incident power; reason
`MODULATOR_DIFFRACTION_IN_ANALYSIS`): the pixel lattice (fill factor below 1) and the vortex spread the light into
directions the trace does not follow. And the device states no reflectance, so the diffraction analysis reports the
delivered power as a proven interval (0 to 0.9555 mW, reason `REFLECTANCE_NOT_STATED`) rather than inventing a
value. Relative powers (the 0.9555 delivered fraction, the focal map) are known.

Verified with os-optics 0.15.0 (no catalog); execution COMPLETED. The model is scalar Fraunhofer diffraction from a
pixelated device: no pixel crosstalk (fringing field) and no polarization dependence. The pattern holds integer drive
levels, so its SHA-256 is the same on every platform unless a pixel's `atan2` phase lands within one ulp of a level
boundary.
