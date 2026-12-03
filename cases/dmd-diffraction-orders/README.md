# Diffraction orders of a generic micromirror device

[简体中文](README.zh-CN.md) · [Agent case sheet](CASE.md)

A 532 nm Gaussian beam (1 mW, waist radius 0.2 mm) meets a generic digital micromirror device: 1920 × 1080 mirrors
at 7.56 µm pitch, fill factor 0.92, mirrors tilting ±12° about the 45° diagonal and a stated mirror reflectance of
0.88. The device is the kit profile `dmd-1920x1080-7.56um`, placed with
`os-optics-kit modulator place --reflectance 0.88 --face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45`: the beam
arrives 24° off the device normal in the plane of the tilt diagonal, so light from an on mirror leaves along the
device normal and light from an off mirror leaves 48° from it. The device shows 8-column stripes (4 on, 4 off) as a
binary pattern; `dmd-stripes.npy` is regenerated from `patterns.json` and bound by SHA-256 in `project.json`.

![3D view: the source LASER, the micromirror device DMD and the planes ON and OFF on the on and off directions](images/iso.png)

The stripes split the light into a grid of diffraction orders: one spacing λ/(8·pitch) along the device's X axis,
λ/pitch along Y. The orders gather around the on direction and the off direction, each cluster weighted by the
envelope of a single tilted mirror. Order (p, q) is p steps along X and q along Y from the direction a flat face
would reflect into.

![Orders of the stripes: engine powers at their direction cosines, the ten strongest of the independent reference circled](images/order-map.png)

## Run it

```bash
os-optics-kit cases copy dmd-diffraction-orders --dest .
cd dmd-diffraction-orders
os-optics-kit cases patterns dmd-diffraction-orders --dest .
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40,6
python check_orders.py check --out checks
```

## What the checks show

`check_orders.py` compares the engine with an independent plane-wave array factor × tilted-mirror envelope (a
square mirror of side pitch·√fill). Flux is conserved per mirror state: each state alone sends into the propagating
orders the light its mirrors receive (fill × its share of the columns), the two states add coherently, and the
propagating orders hold the fill factor.

| Check | Engine | Reference | Outcome |
| --- | --- | --- | --- |
| All mirrors on: direction | along the normal | law of reflection | within 1e-13° |
| All mirrors on: power on `ON` | at most 0.8096 mW (an upper bound) | 1 mW × 0.92 × 0.88 | equal bound |
| All mirrors off: direction | 48.000° from the normal | law of reflection | within 1e-13° |
| Left half on, right half off, 0.05 mm beam on the boundary | on cluster 0.4591, off cluster 0.4609 | 0.46 each (0.5 × fill) | within the 0.0052 the uniform patterns leak across |
| Strongest order (32, −4) | 0.20716 | 0.20720 | within 1 % (here 0.02 %) |
| Next order (33, −4) | 0.08998 | 0.09000 | within 1 % (here 0.02 %) |
| Ten strongest orders: directions | grating equation | — | within 1e-9 |
| 9 mm aperture at 3000 mm (10.6 Rayleigh ranges) on (32, −4) | 0.207164 | the order's power | within 0.1 %, `KNOWN` |
| Aperture halfway to (33, −4) | 7.2e-5 | between orders | below 0.1 % of the order |
| Aperture on (33, −4) | 0.089983 | the order's power | within 0.1 % |
| 0.3 mm aperture at 120 mm (inside the Rayleigh range) | — | near field | `OUT_OF_MODEL_SCOPE` (`COLLECTION_NOT_FAR_FIELD`) |
| Absorbing plane in the collected path | refused | — | `MODULATOR_FIELD_COLLECTION_OBSTRUCTED` |
| `ON` / `OFF` moved to 3000 mm (same 0.05 angular radius) | collected ≤ the trace's bound | trace upper bound | see below |
| Reflectance removed (`set_value` to null) | relative powers unchanged; listed orders ≤ 0.8847 mW, bounded | 0.7786 mW / 0.88 | `REFLECTANCE_NOT_STATED` |
| Rebuild with `modulator place` | equal `project.json` | — | numbers within 1e-9 |
| Rerun of `run/project.json` | identical hashes | — | equal |
| Switch to synthetic product `OS-OPT-TEST-DMD-1920X1080-7P56UM` | identical orders and power budget | — | provenance names the product |

Powers in the order rows are relative to the power incident on the array. The collection projects each direction
straight to the plane, which holds only in the far field of the beam on the device (Rayleigh range about 283 mm
along the footprint): there the engine bounds the error by 0.0043, under its limit 0.01.

## Trace and diffraction

The ray trace follows one on beam and one off beam and states their powers only as upper bounds (share of the spot
× fill × reflectance; reason `MODULATOR_DIFFRACTION_IN_ANALYSIS`): the mirror lattice is a blazed grating that
sends the light into orders the trace does not follow. The diffraction analysis computes them. With `ON` and `OFF`
moved along their axes to 3000 mm:

| Pattern | Plane | Trace upper bound | Collected (diffraction) |
| --- | --- | --- | --- |
| all on | `ON` | 0.8096 mW | 0.7291 mW |
| all off | `OFF` | 0.8096 mW | 4.7e-13 W |
| stripes | `ON` | 0.4048 mW | 0.3535 mW |
| stripes | `OFF` | 0.4048 mW | 0.0850 mW |

With every mirror off, the trace's off beam points at `OFF`, but the strongest lattice order (−3, 3) leaves 3.1° from
it, outside the plane: the bound is not a lower bound. Where the trace sends no beam the analysis finds only
lattice side lobes, below 1e-6 of the light. At 100 mm, where `ON` and `OFF` sit in the Project, the planes are
in the beam's near field and the collection is `OUT_OF_MODEL_SCOPE`.

## Results

| Target | Value | Bound | Assessment |
| --- | --- | --- | --- |
| `on_direction_u`, `on_direction_v` | 0 | ± 1e-6 | MET |
| `off_direction_u`, `off_direction_v` | 0 | ± 1e-6 | MET |

The targets are directions only. A power target on a plane cannot be decided: the trace bounds each beam's power
from above and leaves the light it does not deliver without a stated fate, so even a maximum stays INDETERMINATE.
The diffraction analysis gives the powers (above). With the reflectance removed the direction targets stay MET.

Verified with os-optics 0.15.0 (no catalog); execution COMPLETED. The model is scalar Fraunhofer diffraction from a
pixelated device with each mirror a flat tilted facet: no mirror edge diffraction beyond the facet aperture and no
polarization dependence. The pattern holds integers, so its SHA-256 is the same on every platform. The plane poses
come from `math.sin` / `math.cos` and are rounded (positions to 1e-9 mm, quaternions to 12 decimals); the rebuild
check compares numbers within 1e-9, since the last digit of those functions may differ between platforms.
