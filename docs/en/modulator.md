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

`place`, `set-pattern` and `analyze` then put the device into a Project, change what it shows and summarize the
engine's field analysis of a run (see [Placing a device](#placing-a-device) and [Analysis](#analysis)). They need
os-optics 0.15 or newer, the first engine with the `MODULATOR` model.

## Which package

Typical spatial light modulator (SLM) work needs only the os-optics engine and this command. Choose by the device
and the question:

| Device and question | Use |
| --- | --- |
| DMD (mirrors tilting between two states): patterns, placement, diffraction orders, collected power | The engine and `os-optics-kit modulator`. A DMD holds no liquid crystal, so os-optics-lc never applies. Case `dmd-diffraction-orders` |
| LCOS with a known response: a template's LINEAR response, a catalog product (`--sku`), or a TABLE from a datasheet or measurement that you state (`--response FILE`, `--model`) | The engine and `os-optics-kit modulator`. Case `slm-vortex-fourier` |
| LCOS when the task explicitly needs the liquid-crystal cell: director profile, voltage or gray level to phase, the cell's retardance and polarization behaviour, fitting a cell to stated strokes | Optionally [os-optics-lc](https://github.com/JunLin615/os-optics-lc#using-with-os-optics) computes the response table; the engine and this command then take it like any other |

os-optics-lc is a separate library. Its adapter `os_optics_lc.engine` returns JSON documents of the engine's
contract: `to_modulator_model(...)` a `ModulatorModelV1` (`LCOS_PHASE`) for `place --model`, and
`to_phase_response(...)` one `TabulatedPhaseResponseV1` for `pattern --response FILE`. A `LEVELS` pattern is read
through the placed model's own response, so quantize against the table of the model you place
(`quantization.response_in_model` true), or write `--content PHASE_RAD`. The tables are for normal incidence on the
modulated axis; oblique-incidence and full Jones results stay inside os-optics-lc. They have `data_kind`
`INDEPENDENTLY_COMPUTED`: computed for the declared cell, not measured on a product. Install os-optics-lc beside
os-optics from PyPI:

```bash
python -m pip install os-optics-lc
os-optics-kit modulator place project.json --instance-id SLM --model lc_model.json \
  --pattern vortex --charge 5 --response model --wavelength-nm 532
```

The agent skill states the same routes: `os-optics-kit skills show modulator lcos-dmd.md`.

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

Replace these values with a product's measured ones when you have them. When a task explicitly needs an LCOS
response from a declared liquid-crystal cell, see [Which package](#which-package); that response is computed, not
measured.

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

For a `TABLE`, level selection and `quantization.error_rad` use phase alone. The closest phase wins even if
its field amplitude is small. When the engine reads `LEVELS`, it applies the selected level's `amplitude`
from the device response, or 1 if the table omits it.

`quantization.error_rad` reports the rms, maximum and mean of the shown phase minus the target, wrapped to
`[-pi, pi)`. For an ideal LINEAR 2 pi response the rms is `(2 pi / N) / sqrt(12)`. `response_in_model` says
whether the device model holds the same response at that wavelength. The engine reads a `LEVELS` pattern through
that response; a `PHASE_RAD` pattern needs none.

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

## Placing a device

```bash
os-optics-kit modulator place project.json --instance-id SLM --profile lcos-phase-1920x1200-8um \
  --pattern vortex --charge 5 --response model --wavelength-nm 532 --pattern-file slm-vortex.npy
os-optics-kit modulator place base.json --instance-id DMD --profile dmd-1920x1080-7.56um --reflectance 0.88 \
  --face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45 --pattern stripes --period-px 8 --out project.json
```

`place` adds a modulator component through the engine's own Project operations (`add_optical_model`,
`add_component`) and checks the result with the pattern file before it writes anything. The device is one of:

- `--profile NAME`: a kit profile, built with the engine's native class (`modulator.lcos_phase` or
  `modulator.dmd_tilt`). The Project gets a declared model (`optical_models`, id `lcos` or `dmd`, or `--model-id`)
  and a component with a `custom_part`. The native class records the model as an engine design value: status
  `DESIGN_BASIS` instead of the template's `DECLARED`, and the array's `edge_half_widths_mm`; every other value is
  the template's.
- `--model MODEL.json`: a `ModulatorModelV1` JSON, added as a declared model as given.
- `--sku SKU`: a catalog product, resolved with the active catalog or `--catalog FILE`; `--catalog-version` pins
  the release.

The engine reads a `LEVELS` file through the placed model's own response. The model must declare a response
at the quantization wavelength with the same level count and level phases (modulo 2 pi). If only other wavelengths
or different level phases or counts are available, `place` and `set-pattern` return `RESPONSE_NOT_IN_MODEL`.
With no response at all the engine rejects the edit (`PROJECT_REJECTED`). Both refusals leave existing files unchanged.
When the model declares multiple wavelengths, choosing one for quantization leaves the source wavelength unchanged.
The engine applies the response at the light wavelength to the stored levels.
Use a table calibrated at the light wavelength. For example, with a 532 nm source and table, run

```bash
os-optics-kit modulator place base.json --instance-id SLM --profile lcos-phase-1920x1200-8um \
  --pattern vortex --charge 5 --response measured_table.json --wavelength-nm 532 --out project.json
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
```

- With `--profile`, a `--response FILE` is the placed device's response: it replaces the template's assumed
  `phase_responses` in the declared model, which then states the file's wavelength only (light of another wavelength
  is refused for a `LEVELS` pattern). The output names it in `device.supplied_response`, and the `recipe` says
  `"response": "model"`. Every other template value stays an assumption.
- With your own model, put the TABLE in its `phase_responses` and use `--model M.json --response model`.
  `set-pattern` and a catalog product (`--sku`) never change a model: use `--response model`, or write the phases of
  another response's levels with `--content PHASE_RAD`.

A table file holds one phase in radians per drive level, level 0 first:
`{"kind": "TABLE", "wavelength_nm": "532", "data_kind": "MEASURED", "source": "...", "phase_rad": ["0", "0.0246", ...]}`.

`--reflectance R` states the LCOS reflectance or the DMD mirror reflectance of a profile or model. Without it, the
engine bounds every absolute power behind the device (`REFLECTANCE_NOT_STATED`); relative powers stay known.

The pose is `--position X,Y,Z` with either `--quaternion W,X,Y,Z` or `--face-beam DX,DY,DZ`. `--face-beam` turns
the face toward light travelling along that design direction. `--aoi-deg A` then tilts it so the light arrives `A`
off the face normal, about the device's in-plane axis at `--tilt-axis-deg T` from its +X (0: about X, 90: about Y,
45: the diagonal). The device +X stays as close to the design +X as the face allows. On the generic DMD
(+12 deg about the 45 deg diagonal), `--aoi-deg 24 --tilt-axis-deg 45` sends the on light along the face normal.
For a DMD the output also gives `mirror_directions`: where the on and off light leave, and their angle from the
normal.

The pattern options are the `pattern` options above, with `--pattern KIND` naming the kind. The `.npy` file is
written beside the output Project as `--pattern-file` (default `ID-KIND.npy`) and bound by SHA-256 (`FILE`).
`--pattern uniform --value V` states a `UNIFORM` pattern instead, with no file. Without `--pattern`, an LCOS shows
phase 0 and a DMD has every mirror on. `--levels` or a `--response` file without `--pattern`, or beside `uniform`,
would not be applied and is refused (`BAD_ARGUMENT`). The output Project is `--out` (default: the input, edited in place). It
also gives the pose, the `recipe` (the pattern request, as a case's `patterns.json` entry), the engine operations
and the new Project and engine input hashes.

`set-pattern PROJECT --instance-id ID --pattern KIND ...` changes what a placed device shows, through the engine's
`set_value` operation at `components/ID/modulator_pattern`.

A pattern file that exists with other bytes is refused (`OUTPUT_EXISTS`) unless you pass `--overwrite`. The new file
replaces the old one only after the engine accepts the edited Project: a refused edit leaves every file as it was.
Even with `--overwrite`, an edit written to another Project file (`--out`) may not replace a pattern file the input
Project still binds with other bytes (`OUTPUT_EXISTS`, `bound_by`); name another `--pattern-file`. Run the
Project with the pattern files beside it: `os-optics project run project.json --out-dir run` finds them there, or
give `--pattern-dir DIR`. The run copies them into the run directory, so `run/project.json` runs again.

The kit's commands read the pattern files from the folder of the Project they are given and put them beside every
Project they write: `edit --out`, the samples of a study, `field-points`, `optimize` and `architecture`. `edit` refuses
to replace a file of the same name with other bytes (`OUTPUT_EXISTS`) unless you pass `--overwrite`.

## Analysis

```bash
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40,6 --top 5
os-optics-kit modulator analyze run --device DMD --collection C --out collection.json
```

`analyze` runs the engine's modulator field analysis of one device of a run (`os-optics results modulator`) and
prints a short summary. The output is one of:

- `--fourier-lens-mm F` (`FOURIER_LENS`): the field in the back focal plane of an ideal lens, `--samples` points
  over `±--half-extent-mm`;
- `--orders PX,PY` (`ORDERS`): the diffraction orders of a pattern with that period in pixels, up to
  `--max-order` (`N` for both axes, or `P,Q` per axis; default 3). The engine refuses an order table of too many
  direction bins (`MODULATOR_FIELD_GRID_TOO_LARGE`), so bound each axis by the orders it needs: orders along an
  axis of period P are λ/(P·pitch) apart. The 8-column stripes of `dmd-diffraction-orders` take
  `--max-order 40,6`: one bound for both axes large enough for p = 32 (`--max-order 40`) asks for 81 × 81 orders,
  more bins than one evaluation holds (os-optics 0.19.0 refuses it; an Engine that takes such a table one lattice
  period at a time gives the same orders, more slowly), and a smaller one misses the strongest order (32, −4);
- `--collection OBS` (`COLLECTION`): the power through the active area of a plane of the run;
- `--request R.json`: any engine request; with none of these, the device plane.

The summary gives the power basis (what the relative powers divide by), the power incident on the array, the
delivered relative power and power, and then, per output:

- `FOURIER_LENS`: the peak, the centroid and, for a dark centre, `shape` `RING` with the ring diameter along u and
  v (the brightest point on each side of the centroid);
- `ORDERS`: the `--top` strongest orders (p, q, direction cosines, relative power) and the power in the listed
  orders;
- `COLLECTION`: the collected relative power and power.

An absolute power is `KNOWN` or `BOUNDED` with its interval and reason. `model_scope` says whether the analysis stays
inside its model: `OUT_OF_MODEL_SCOPE` with the reasons (for example `NA_ABOVE_SCALAR_LIMIT`,
`COLLECTION_NOT_FAR_FIELD`) and the failed validity checks, else `IN_MODEL_SCOPE`; the focal-plane peak and ring
carry the state of the map they come from. `--out FILE` also writes the engine's full analysis document. The status is `INCOMPLETE` (exit 2) when a budget stopped the analysis.

## Cases

Two cases use these commands, each checked by its own script against an independent reference:

- [slm-vortex-fourier](../../cases/slm-vortex-fourier/README.md): a charge +5 vortex on the 1920 x 1200 LCOS. The
  focal ring is within 0.04 % of a Hankel integral, the winding is +5 (and -5 reversed), and an 8-pixel blaze puts
  its first order on the side its sign says.
- [dmd-diffraction-orders](../../cases/dmd-diffraction-orders/README.md): 4-on/4-off stripes on the 7.56 um DMD at
  24 deg. On and off light follow the law of reflection, each mirror state sends out the light its mirrors receive,
  the orders match an array factor times the mirror envelope within 1 %, and an aperture moved in the far field
  collects one order, then nothing, then the next. The trace states the powers behind the mirrors only as upper
  bounds (the lattice diffracts the light into orders the trace does not follow); the case compares them with the
  diffraction analysis.

A case does not commit its pattern files. Its `patterns.json` holds the pattern recipes, and `project.json` binds
the SHA-256 of each file. `os-optics-kit cases patterns NAME --dest DIR` writes them again. `cases verify`
regenerates them, compares each SHA-256 with `project.json` and reports a difference as a `MISMATCH` before any
run. Integer patterns (`LEVELS`, `BINARY`) give the same bytes on every platform. A level computed from a float
phase can still differ if `atan2` or a rounding step lands within one ulp of a level boundary.

## Python

```python
from os_optics_kit import modulator as M

model = M.profile("lcos-phase-1920x1200-8um")["model"]
phase = M.generate("vortex", model, charge=5)
levels, shown, error = M.quantize(phase, M.linear_response(256, 532))
data = M.npy_bytes(levels, "LEVELS")
```

`quantize` and `npy_bytes` also take a phase you compute yourself, for example a Gerchberg-Saxton hologram.

```python
from os_optics_kit import modulator_place as mp

recipe = mp.pattern_recipe("vortex", params={"charge": 5, "wavelength_nm": 532}, response="model",
                           file_name="slm-vortex.npy")
mp.place("project.json", "SLM", profile="lcos-phase-1920x1200-8um", pattern=recipe)
pose = mp.facing_pose((0, 0, -1), aoi_deg=24, tilt_axis_deg=45)  # quaternion, axes, specular direction
summary = mp.analyze("run", "SLM", {"output": {"kind": "FOURIER_LENS", "focal_length_mm": 100}})["summary"]
```

## Exit codes

0 `COMPLETED` or `EDITED`; 2 `INCOMPLETE` (an analysis a budget stopped); 4 refused. Refusal codes include
`PROFILE_UNKNOWN`, `PATTERN_KIND_UNSUPPORTED`, `PARAMETER_MISSING`, `RESPONSE_NOT_AT_WAVELENGTH`, `LEVELS_MISMATCH`,
`RESPONSE_NOT_IN_MODEL`, `PATTERN_INVALID`, `OUTPUT_EXISTS`, `DUPLICATE_ID`, `MODEL_NOT_RESOLVED`, `NOT_A_MODULATOR`, `PROJECT_REJECTED`, an
engine analysis refusal such as `MODULATOR_FIELD_COLLECTION_OBSTRUCTED`, and `ENGINE_FEATURE_UNAVAILABLE` (the
installed engine has no `MODULATOR` model).
