# modulator: LCOS, DMD and liquid-crystal cell physics

Read this page to choose the route for a spatial light modulator (SLM, 空间光调制器) task. The default is the
os-optics engine plus `os-optics-kit modulator`; nothing else is needed for typical SLM, LCOS or DMD work.

## DMD (digital micromirror device, 数字微镜)

Engine + kit only. A DMD tilts mirrors; it holds no liquid crystal, so os-optics-lc never applies, not even for
its diffraction orders. `profiles --mechanism DMD_BINARY_TILT` (or `--sku`, `--model`), a binary `pattern`,
`place --face-beam ... --aoi-deg ...`, `os-optics project run`, then `analyze --orders PX,PY` or `--collection`.
Worked case: `os-optics-kit cases copy dmd-diffraction-orders --dest .`.

## LCOS phase modulator with a known response

Engine + kit. A template's LINEAR response, a catalog product (`--sku`) or a response you state yourself (a
`TabulatedPhaseResponseV1` TABLE from a datasheet or measurement, `--response FILE`, or a `ModulatorModelV1`,
`--model`) is all the engine needs to quantize levels, place the device and analyze the run. Worked case:
`os-optics-kit cases copy slm-vortex-fourier --dest .`.

## LCOS from liquid-crystal cell physics (optional)

Only when the task explicitly asks for the cell itself: nematic director, voltage or gray level to phase,
retardance, polarization or oblique incidence, or fitting a cell to stated strokes. Then the separate os-optics-lc
library computes the response; the kit and engine use it as above:

- `os_optics_lc.engine.to_modulator_model(...)` returns a `ModulatorModelV1` (`LCOS_PHASE`); saved as JSON:
  `modulator place P.json --instance-id SLM --model lc_model.json ...`;
- `to_phase_response(...)` returns a TABLE response; saved as JSON: `modulator pattern ... --response resp.json`.

os-optics-lc is unreleased: install it from GitHub
(`python -m pip install "os-optics-lc @ git+https://github.com/JunLin615/os-optics-lc"`) beside os-optics. Its
guide, with the cell inputs and the handoff conventions:
https://github.com/JunLin615/os-optics-lc#using-with-os-optics

Its tables are `INDEPENDENTLY_COMPUTED` for the declared cell: report them so, not as a measured product response.
