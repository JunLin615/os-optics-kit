# Modulator profiles and drive patterns

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/modulator.md)

`os-optics-kit modulator` prepares a spatial light modulator for an os-optics Project. It covers a reflective
LCOS phase modulator and a digital micromirror device (DMD). It gives you two things:

- **Profiles**: vendor-neutral device templates. Each one is written as the engine's `ModulatorModelV1` JSON
  (model kind `MODULATOR`) and checked against the installed engine's contract.
- **Patterns**: drive patterns computed for the device's exact pixel grid. A pattern can be wrapped, quantized to
  drive levels and written as a NumPy `.npy` file. The output states the file's SHA-256 and the
  `ModulatorPatternV1` FILE JSON that binds the file to a placed component.

Patterns are generated, not stored: the same command gives the same bytes and the same SHA-256.

## Profiles

```bash
os-optics-kit modulator profiles --mechanism LCOS_PHASE --wavelength-nm 633
os-optics-kit modulator profile lcos-phase-1920x1200-8um --out slm.json
```

| Profile | Mechanism | Grid | Pitch | Fill | Response or tilt |
| --- | --- | --- | --- | --- | --- |
| `lcos-phase-1920x1200-8um` | `LCOS_PHASE` | 1920 x 1200 | 8 um | 0.9555 | LINEAR 2 pi / 256 levels at 450, 532, 808 nm |
| `lcos-phase-1920x1080-8um` | `LCOS_PHASE` | 1920 x 1080 (historical test dimension) | 8 um | 0.9555 | as above |
| `lcos-phase-3840x2160-3.74um` | `LCOS_PHASE` | 3840 x 2160 (4K class) | 3.74 um | 0.9 | LINEAR 2 pi / 1024 levels at 532, 1064 nm |
| `dmd-1920x1080-7.56um` | `DMD_BINARY_TILT` | 1920 x 1080 | 7.56 um | 0.92 | +12 / -12 deg about the 45 deg diagonal |
| `dmd-1920x1080-10.8um` | `DMD_BINARY_TILT` | 1920 x 1080 (10.8 um class) | 10.8 um | 0.92 | +12 / -12 deg about the 45 deg diagonal |

`profiles` filters by `--mechanism`, `--pitch-um` (within 0.5 %) and `--resolution COLUMNSxROWS`, and needs no
engine. With `--wavelength-nm`, each LCOS row states the response at that wavelength (`AT`) or the nearest one
(`NEAREST`, with `offset_nm`). `profile NAME` prints the validated model, its `assumptions` and that response
selection. `--out FILE` also writes the model JSON on its own.

The templates are generic. Their status is `DECLARED`: the values a Project author states for a device the
Project declares. Every response has `data_kind` `ASSUMED`. `assumptions` names each generic value:

- the fill factor; for the 8 um LCOS, `(7.82 / 8)^2`, an 8 um pixel with a 0.18 um gap;
- the modulated polarization along +X;
- the 2 pi LINEAR calibration;
- the DMD tilt geometry;
- the unstated reflectance. Without a stated reflectance, every power behind the device is an upper bound.

Replace these values with a product's measured ones when you have them.

## Patterns

```bash
os-optics-kit modulator pattern vortex-blaze --model slm.json --charge 5 --period-px 8 \
  --levels 256 --response model --wavelength-nm 532 --out vortex.npy --png vortex.png
os-optics-kit modulator pattern stripes --profile dmd-1920x1080-7.56um --period-px 4 --angle-deg 45 --out stripes.npy
```

| Kind | Options | Pattern |
| --- | --- | --- |
| `uniform` | `--value` | one phase (rad) on every pixel; 0 or 1 on a DMD |
| `blaze` | `--period-px P --angle-deg A --sign 1\|-1` | `sign * 2 pi u / P` |
| `binary-grating`, `stripes` | `--period-px P --angle-deg A --duty D --depth-rad PHI` | 1 on the first `D` of each period (LCOS phase `PHI`, default pi) |
| `checkerboard` | `--cell-px N --depth-rad PHI` | cells of N x N pixels, starting with 0 at pixel (0, 0) |
| `vortex` | `--charge L --centre-mm X,Y` | `L atan2(y - Y, x - X)` |
| `lens` | `--focal-length-mm F --wavelength-nm W --centre-mm X,Y` | `-pi r^2 / (W F)`: F > 0 focuses (a Fresnel lens once wrapped) |
| `vortex-blaze` | the vortex and blaze options | vortex plus blaze |

Here `u = c cos(A) - r sin(A)` counts pixels along the grating direction from pixel (0, 0). `c` is the column and
`r` the row, and row indices run along -Y. So a `P`-pixel blaze over `P` levels is the staircase `0, 1, ..., P - 1`.
A DMD shows the binary kinds only: `uniform`, `binary-grating`/`stripes` and `checkerboard`.

### Conventions

The patterns follow the engine's `ModulatorModelV1` conventions.

- Arrays are `[row][column]`. Column `c` is centred at `x = (c - (Nx - 1) / 2) * pitch_x`, and row `r` at
  `y = ((Ny - 1) / 2 - r) * pitch_y`. Row 0 is at +Y and column 0 at -X: seen from +Z (where light arrives)
  with +Y up, pixel (0, 0) is the top-left pixel.
- A pixel multiplies the reflected field by `exp(+i phase)`. A phase rising along +X steers the first order
  toward +X; a positive vortex charge winds counterclockwise seen from +Z.
- The component's pose decides which physical corner of a product is pixel (0, 0). If your device flips the
  displayed image, include that flip in the pattern you load.

### Wrapping and quantization

Phases are wrapped to `[0, 2 pi)` (`--wrap none` keeps them unwrapped). Quantization to drive levels uses one of
three responses:

- `--response FILE`: a LINEAR or TABLE phase response JSON (`LinearPhaseResponseV1` / `TabulatedPhaseResponseV1`).
- `--response model`: the device model's response at exactly `--wavelength-nm`.
- `--levels N` alone: a LINEAR response, 2 pi over N levels at `--wavelength-nm`.

A LINEAR response gives drive level `g` the phase `stroke * g / levels`. By default every pixel gets the level
whose phase is nearest to the target modulo 2 pi. This inverts any table, monotonic or not; an exact tie goes to
the lowest level. `--wrap stroke` (LINEAR only) takes `round(phase * levels / stroke) mod levels` instead: the
phase is wrapped to the device stroke.

`quantization.error_rad` reports the rms, maximum and mean of the shown phase minus the target, wrapped to
`[-pi, pi)`. For an ideal LINEAR 2 pi response the rms is `(2 pi / N) / sqrt(12)`. `response_in_model` says
whether the device model holds the same response at that wavelength. The engine needs that response to read a
`LEVELS` pattern; a `PHASE_RAD` pattern needs none.

The file holds levels (`LEVELS`: uint8 up to 256 levels, else uint16) unless `--content PHASE_RAD` asks for the
phases of the chosen levels. An unquantized LCOS pattern is `PHASE_RAD` (float64). A DMD pattern is `BINARY`
(uint8 0/1).

### Files

- `--out NAME.npy`: NumPy format 1.0, C order, little-endian, written without pickle. The name must be a bare
  `.npy` file name the engine accepts (letters, digits, `.`, `_`, `-`). Put the file beside the Project and
  copy `modulator_pattern` from stdout into the component.
- `--png FILE --png-bits 8|16`: a grayscale PNG for a display upload. Its row 0 is pattern row 0. `PHASE_RAD`
  maps 2 pi to full scale (`round(phase / 2 pi * 2^bits) mod 2^bits`), `LEVELS` writes the level, and `BINARY`
  writes 0 or full scale. There is no device-specific bit packing.
- An existing file is refused (`OUTPUT_EXISTS`) unless you pass `--overwrite`.

## Python

```python
from os_optics_kit import modulator as M

model = M.profile("lcos-phase-1920x1200-8um")["model"]
phase = M.generate("vortex", model, charge=5)
levels, shown, error = M.quantize(phase, M.linear_response(256, 532))
data = M.npy_bytes(levels, "LEVELS")
```

`quantize` and `npy_bytes` also take a phase you compute yourself, for example a Gerchberg-Saxton hologram.

## Exit codes

0 `COMPLETED`; 4 refused, for example `PROFILE_UNKNOWN`, `PATTERN_KIND_UNSUPPORTED`, `PARAMETER_MISSING`,
`RESPONSE_NOT_AT_WAVELENGTH`, `LEVELS_MISMATCH`, `PATTERN_INVALID`, `OUTPUT_EXISTS`, or `ENGINE_FEATURE_UNAVAILABLE`
(the installed engine has no `MODULATOR` model).
