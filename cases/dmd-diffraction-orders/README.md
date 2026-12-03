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
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40
python check_orders.py check --out checks
```

## What the checks show

`check_orders.py` compares the engine with an independent plane-wave array factor × tilted-mirror envelope (a
square mirror of side pitch·√fill), normalized so the propagating orders hold the fill factor.

| Check | Engine | Reference | Outcome |
| --- | --- | --- | --- |
| All mirrors on: direction | along the normal | law of reflection | within 1e-13° |
| All mirrors on: power | 0.8096 mW | 1 mW × 0.92 × 0.88 | equal |
| All mirrors off: direction | 48.000° from the normal | law of reflection | within 1e-13° |
| Strongest order (32, −4) | 0.24998 | 0.25002 | within 1 % (here 0.02 %) |
| Next order (33, −4) | 0.10860 | 0.10862 | within 1 % |
| Ten strongest orders: directions | grating equation | — | within 1e-9 |
| 0.3 mm aperture at 120 mm on (32, −4) | 0.24998 | the order's power | within 0.1 % |
| Aperture halfway to (33, −4) | 3.1e-7 | between orders | below 0.1 % of the order |
| Aperture on (33, −4) | 0.10860 | the order's power | within 0.1 % |
| Absorbing plane in the collected path | refused | — | `MODULATOR_FIELD_COLLECTION_OBSTRUCTED` |
| Reflectance removed (`set_value` to null) | relative powers unchanged; listed orders ≤ 0.8826 mW, bounded | 0.7766 mW / 0.88 | `REFLECTANCE_NOT_STATED` |
| Rerun of `run/project.json` | identical hashes | — | equal |
| Switch to synthetic product `OS-OPT-TEST-DMD-1920X1080-7P56UM` | identical orders and power budget | — | provenance names the product |

Powers in the order rows are relative to the power incident on the array.

## Results

| Target | Value | Bound | Assessment |
| --- | --- | --- | --- |
| `on_power` | 0.4048 mW | ≥ 0.4008 mW | MET |
| `off_power` | 0.4048 mW | ≥ 0.4008 mW | MET |
| `on_direction_u` | 0 | ± 1e-6 | MET |
| `off_direction_u` | 0 | ± 1e-6 | MET |

Light that falls between the mirrors, or that the mirrors absorb, has no stated fate in the model, so the power on a
plane is a lower bound: a target with only a minimum is decided, one with a maximum would stay INDETERMINATE. With
the reflectance removed, the two power targets turn INDETERMINATE and the direction targets stay MET.

Verified with os-optics 0.15.0 (no catalog); execution COMPLETED. The model is scalar Fraunhofer diffraction from a
pixelated device with each mirror a flat tilted facet: no mirror edge diffraction beyond the facet aperture and no
polarization dependence. The pattern holds integers, so its SHA-256 is the same on every platform.
