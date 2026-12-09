---
name: modulator
description: Generic LCOS phase and DMD profiles as os-optics ModulatorModelV1 JSON, generated drive patterns (blaze, gratings, vortex, lens, checkerboard) quantized to levels as .npy with SHA-256, placing a device into a Project with its pattern bound, and a summary of the engine's modulator field analysis.
version: 0.2.0
command: os-optics-kit modulator
requires: os-optics>=0.16,<0.17
kind: tool
---

# modulator

## When to use

- Route (DMD, LCOS, measured TABLE, os-optics-lc only for cell physics): `tools/modulator/lcos-dmd.md`.
- An SLM for a Project: a vendor-neutral template by mechanism, pitch, resolution or wavelength.
- A drive pattern for its exact grid, quantized through a LINEAR or TABLE response, bound by SHA-256.
- Placing the device (pose, or facing a beam at an angle of incidence) and reading a run's focal ring,
  diffraction orders or collected power.

## When not to use

- A product's measured response or reflectance: state it in the model; templates assume them.
- Hologram design: compute the phase, then `quantize` and `npy_bytes` (`os_optics_kit.modulator`).

## Inputs

- `profiles [--mechanism M] [--wavelength-nm W] [--pitch-um P] [--resolution 1920x1200]`; `profile NAME`.
- `pattern KIND (--profile NAME | --model M.json) --out N.npy`: `uniform` (`--value`), `blaze` (`--period-px
  --angle-deg --sign`), `binary-grating`/`stripes` (`--duty --depth-rad`), `checkerboard` (`--cell-px`),
  `vortex` (`--charge --centre-mm`), `lens` (`--focal-length-mm`), `vortex-blaze`; DMD: binary kinds only.
  Quantize: `--levels N`, `--response FILE|model`, `--wavelength-nm`, `--wrap`, `--content`; `--png`.
- `place PROJECT --instance-id ID (--profile | --model | --sku [--catalog F])`, `--reflectance R`,
  `--position X,Y,Z`, `--quaternion` or `--face-beam DX,DY,DZ --aoi-deg A --tilt-axis-deg T`,
  `--pattern KIND` + pattern options, `--pattern-file`, `--out`.
- `set-pattern PROJECT --instance-id ID --pattern KIND ...`.
- `analyze RUN --device ID (--fourier-lens-mm F | --orders PX,PY [--max-order N|P,Q] | --collection OBS |
  --request R.json)`.

## Outputs

Stdout JSON. `pattern`: `file.sha256`, `modulator_pattern` (FILE JSON), `quantization.error_rad`. `place`:
pose, `facing`, `mirror_directions` (DMD on/off), `modulator_pattern`, `recipe`, `project_hash`. `analyze`:
`power_basis`, delivered power, focal `shape`/`ring_diameter_um`, top `orders`, `collected_power_W`; a power is
`KNOWN` or `BOUNDED` with its reason. Exit 0 COMPLETED/EDITED, 2 INCOMPLETE, 4 refused (`OUTPUT_EXISTS`,
`DUPLICATE_ID`, `NOT_A_MODULATOR`, `RESPONSE_NOT_IN_MODEL`, `ENGINE_FEATURE_UNAVAILABLE`, engine codes).

## Minimal example

```
os-optics-kit modulator place p.json --instance-id SLM --profile lcos-phase-1920x1200-8um --pattern vortex --charge 5 --response model --wavelength-nm 532
os-optics project run p.json --out-dir run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
```

## Limits

- Arrays `[row][column]`, row 0 at +Y, column 0 at -X, field times `exp(+i phase)`: +L vortices wind
  counterclockwise seen from +Z. Device-side flips are yours.
- Templates: status `DECLARED`, responses `ASSUMED`, reflectance unstated (absolute powers then bounded).
- Levels are quantized through the model's response at the light's wavelength.
- Pattern files sit beside the Project (or `--pattern-dir`); cases keep recipes in `patterns.json`.
- Needs an engine with the MODULATOR model, except `profiles`.

## Version

0.2.0 (os-optics-kit 0.6.0): place, set-pattern, analyze. 0.1.0: profiles and patterns.
