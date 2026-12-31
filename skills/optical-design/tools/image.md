---
name: image
description: Render an angular PNG through field-dependent geometric PSFs with floating-point detector weights and per-wavelength energy accounting.
version: 0.2.0
command: os-optics-kit image
requires: os-optics>=0.19,<0.20; os-optics-kit[image]
kind: tool
---

# image

## When to use

- Visualize how a saved prescription maps an angular scene onto an image plane, including wide geometric PSF tails.
- Compare prescriptions with the same source image, angular extent, detector geometry and preview exposure.

## When not to use

- Diffraction, coherent illumination or stray-light ghost paths.
- For optical MTF curves use `mtf`; for measured slanted-edge SFR use `sfr`.

## Inputs

- A saved run, source and monitoring plane IDs, and an opaque sRGB PNG.
- Three existing source wavelengths in RGB order, full field width and height, detector size and pixel pitch.
- `--source-subdivisions N` samples each pixel at N × N subcell centers with unchanged linear density and field extent. Default 1 places the entire weight at the pixel center. Keep 1 for intentional point samples.
- A multi-configuration run needs `--configuration ID`. See `image simulate --help` for field sampling, pupil sampling and detector offset.

## Outputs

- `image-linear.npz`: floating-point detector weights, wavelengths and per-wavelength energy accounting.
- `preview.png`: sRGB display preview with an explicit fixed exposure.
- `image-simulation.json`: provenance and launched, transmitted, window-inside and window-outside weights. Both summary and manifest report source sampling and warn that convergence is unchecked.

## Minimal example

```bash
os-optics-kit image simulate run chart.png --source SRC --monitor IMAGE \
  --field-width-deg 8 --field-height-deg 6 --rgb-wavelengths-nm 656.3 546.1 486.1 \
  --width 1800 --height 1200 --pixel-pitch-mm 0.008 --out image-result
```

## Limits

- A coarse source grid can cause false ripple even with correct energy. For extended scenes double N at fixed settings until successive linear images and energy sums agree within tolerance. For N > 1 the refined grid is limited to 8,388,608 samples. Leave convergence open if the budget runs out.
- Direct geometric paths only. Check field, pupil and detector sampling separately.
- Use the float arrays for analysis and the PNG for viewing.

## Version

0.2.0 adds source subdivision and sampling warnings.
0.1.0 (os-optics-kit 0.6.0).
