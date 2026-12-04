# modulator: LCOS, DMD and liquid-crystal cell physics

Read this page to choose the route for a spatial light modulator (SLM, 空间光调制器) task. The default is the
os-optics engine plus `os-optics-kit modulator`; nothing else is needed for typical SLM, LCOS or DMD work.

## DMD (digital micromirror device, 数字微镜)

Engine + kit only. A DMD tilts mirrors; it holds no liquid crystal, so os-optics-lc never applies, not even for
its diffraction orders. Pick a template with `profiles --mechanism DMD_BINARY_TILT` (or place a catalog product
with `place --sku`, your own model with `place --model`), a binary `pattern`, `place --face-beam ... --aoi-deg ...`,
`os-optics project run`, then `analyze --orders PX,PY` or `--collection`.
Worked case: `os-optics-kit cases copy dmd-diffraction-orders --dest .`.

## LCOS phase modulator with a known response

Engine + kit. A template's LINEAR response, a catalog product (`--sku`) or a response you state yourself (a
`TabulatedPhaseResponseV1` TABLE from a datasheet or measurement, or a `ModulatorModelV1`, `--model`) is all the
engine needs to quantize levels, place the device and analyze the run. Worked case:
`os-optics-kit cases copy slm-vortex-fourier --dest .`.

A measured TABLE file is placed with a profile as the device's response (format, run, check, other devices:
`tools/modulator/measured-table.md`):

```
os-optics-kit modulator place base.json --instance-id SLM --profile lcos-phase-1920x1200-8um --pattern vortex --charge 5 --response measured_table.json --wavelength-nm 532 --out project.json
```

The engine reads `LEVELS` through the placed model's response; levels quantized through another are refused
(`RESPONSE_NOT_IN_MODEL`).

## LCOS from liquid-crystal cell physics (optional)

Only when the task explicitly asks for the cell itself: nematic director, voltage or gray level to phase, the
cell's retardance and polarization behaviour, or fitting a cell to stated strokes. Then the separate os-optics-lc
library computes the response; the kit and engine use it as above:

- `os_optics_lc.engine.to_modulator_model(...)` returns a `ModulatorModelV1` (`LCOS_PHASE`); save it as JSON and
  place it: `modulator place P.json --instance-id SLM --model lc_model.json ... --response model`;
- `to_phase_response(...)` returns one TABLE (`--response resp.json` of `pattern`). Levels quantized with it are
  read through the placed model's own response: use it with that same model (`quantization.response_in_model`
  true), else write `--content PHASE_RAD`.

The handoff tables are for normal incidence on the modulated axis; oblique-incidence and full Jones results stay
inside os-optics-lc and do not enter a Project run.

Install os-optics-lc beside os-optics from PyPI
(`python -m pip install os-optics-lc`). Its guide, with the cell
inputs and the handoff conventions:
https://github.com/JunLin615/os-optics-lc#using-with-os-optics

Its tables are `INDEPENDENTLY_COMPUTED` for the declared cell: report them so, not as a measured product response.
