---
name: modulator
description: Generic LCOS phase and DMD device profiles as validated os-optics ModulatorModelV1 JSON, and generated drive patterns (blaze, gratings, vortex, lens, checkerboard) wrapped and quantized to levels, written as .npy with SHA-256 and the FILE pattern JSON.
version: 0.1.0
command: os-optics-kit modulator
requires: os-optics>=0.15,<0.16
kind: tool
---

# modulator

## When to use

- A spatial light modulator device for a Project: pick a vendor-neutral template by mechanism, pitch,
  resolution or wavelength and emit its `ModulatorModelV1` JSON.
- A drive pattern for that device: generate it for the exact grid, quantize it through a LINEAR or TABLE
  response and bind the `.npy` file to the component by its SHA-256.

## When not to use

- A product's measured response or reflectance: state it in the model; templates assume them.
- Diffraction orders, focal patterns or powers: run the Project with the engine.
- Hologram design (Gerchberg-Saxton and similar): compute the phase yourself, then quantize and write it
  with the Python functions `quantize` and `npy_bytes` of `os_optics_kit.modulator`.

## Inputs

- `profiles [--mechanism LCOS_PHASE|DMD_BINARY_TILT] [--wavelength-nm W] [--pitch-um P] [--resolution 1920x1200]`.
- `profile NAME [--wavelength-nm W] [--out MODEL.json]`.
- `pattern KIND (--profile NAME | --model MODEL.json) --out NAME.npy`, KIND `uniform` (`--value`), `blaze`
  (`--period-px --angle-deg --sign`), `binary-grating`/`stripes` (`--period-px --angle-deg --duty --depth-rad`),
  `checkerboard` (`--cell-px`), `vortex` (`--charge --centre-mm X,Y`), `lens` (`--focal-length-mm
  --wavelength-nm`), `vortex-blaze`. A DMD takes the binary kinds only.
- Quantization: `--levels N`, `--response FILE|model`, `--wavelength-nm`, `--wrap 2pi|stroke|none`,
  `--content PHASE_RAD|LEVELS`; `--png FILE --png-bits 8|16`.

## Outputs

Stdout JSON. `profile`: `model`, `assumptions`, `response` (`AT`/`NEAREST`). `pattern`: `file` (`sha256`, dtype,
shape), `modulator_pattern` (FILE JSON for the component), `quantization` (`response`, `error_rad` rms/max,
`response_in_model`), `png`. Exit 0 COMPLETED, 4 refused (`PROFILE_UNKNOWN`, `PATTERN_KIND_UNSUPPORTED`,
`PARAMETER_MISSING`, `RESPONSE_NOT_AT_WAVELENGTH`, `OUTPUT_EXISTS`, `ENGINE_FEATURE_UNAVAILABLE`).

## Minimal example

```
os-optics-kit modulator profiles --mechanism LCOS_PHASE --wavelength-nm 532
os-optics-kit modulator profile lcos-phase-1920x1200-8um --out slm.json
os-optics-kit modulator pattern vortex-blaze --model slm.json --charge 5 --period-px 8 --levels 256 --response model --wavelength-nm 532 --out vortex.npy
```

## Limits

- Arrays are `[row][column]`, row 0 at +Y, column 0 at -X, field times `exp(+i phase)`: a phase rising along +X
  steers toward +X; `+L` vortices wind counterclockwise seen from +Z. Device-side flips are yours to apply.
- Templates are generic (status `DECLARED`, responses `ASSUMED`, reflectance unstated); read `assumptions`.
- Levels need a response at exactly the light's wavelength in the model (`response_in_model`).
- `profile` and `pattern` need an engine with the MODULATOR model; `profiles` needs no engine.
- The PNG is a plain grayscale image (2 pi = full scale), with no device packing.

## Version

0.1.0 (os-optics-kit 0.6.0): profiles, patterns, quantization, .npy and PNG output.
