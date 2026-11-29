# Geometric image simulation

English · [简体中文](../zh-CN/image-simulation.md)

`os-optics-kit image simulate` projects an angular image through the full sampled pupil of a saved optical system. The Engine traces direct geometric paths at a grid of fields and composes a floating-point detector image. Rays landing on the detector contribute at their actual positions, including wide PSF tails. The energy ledger records the weight outside the requested detector window separately.

Install the PNG dependency with `python -m pip install "os-optics-kit[image]"`. The command needs an Engine build that provides geometric PSF tracing and image rendering. Older builds report `ENGINE_FEATURE_UNAVAILABLE`.

## Run

```bash
os-optics project run project.json --out-dir run
os-optics-kit image simulate run chart.png --source SRC --monitor IMAGE \
  --field-width-deg 8 --field-height-deg 6 --rgb-wavelengths-nm 656.3 546.1 486.1 \
  --width 1800 --height 1200 --pixel-pitch-mm 0.008 --out image-result
```

- Use an opaque single-frame PNG with up to 8 bits per channel. The tool interprets the PNG samples as sRGB independently of embedded color metadata and converts them to linear values. Convert PNGs with a different color encoding to sRGB first. `--rgb-wavelengths-nm` assigns three distinct wavelengths already configured for the named source, in R, G, B order.
- Width and height in degrees set the scene's full angular extent around the source axis. Source columns increase toward local +x and the top row is at positive local y.
- Detector dimensions count columns and rows. Pixels are square and `--pixel-pitch-mm` gives their pitch. The window is centered at monitor-local `(--center-u-mm, --center-v-mm)`, default `(0, 0)`. Output columns increase along +u and the top row is at positive v relative to the detector center. An optical image can be inverted by the prescription.
- The default PSF grid is 5 × 5 fields with 64 pupil samples per axis at each field and wavelength. Use `--field-grid-x`, `--field-grid-y` and `--launch-grid` to check convergence of both the image and its energy. The Engine derives the finite launch radius from the optical model where possible. Supply `--launch-radius-beam-radii` if the model requires an explicit radius.
- The default `--weighting transmitted` uses optical throughput per accepted ray. `--weighting uniform` gives accepted rays equal weight per pupil sample for geometric comparisons. For runs with configurations, select one with `--configuration ID`.

## Read the result

| File | Contents |
| --- | --- |
| `image-linear.npz` | Floating-point `pixels` with shape `(rows, columns, wavelengths)`, `wavelengths_nm` and the four per-line ledger arrays. Pixel values are integrated detector weights. |
| `image-simulation.json` | Run identity, input hash, source and monitor IDs, ray sampling, detector geometry, the energy ledger and output hashes. |
| `preview.png` | 8-bit sRGB visualization. Its fixed linear gain is `exposure × detector_pixel_count / scene_area_deg²`, followed by display clipping and encoding. Use identical settings for a visual comparison. |

The source is a relative scene weight density per square degree of angular coordinates. The Engine integrates this density across input pixels. Per wavelength, `launched_weight` is the incident scene weight, `transmitted_weight` is the direct geometric weight delivered to the image plane, `inside_weight` landed on the detector and `outside_weight` landed beyond the detector window. `inside_weight + outside_weight` accounts for the transmission. The sum of `pixels` over both detector axes gives `inside_weight`. Preview exposure affects only `preview.png`; use the NPZ or JSON to measure dim tails.

The model covers direct geometric imaging from a far-field angular scene. Choose the detector coverage and sampling for the geometry of interest and check convergence before interpreting small differences.
