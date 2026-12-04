# modulator: an LCOS with a measured response table

Engine + kit; os-optics-lc is not needed.

## 1. The table file

`measured_table.json`: the phase in radians of every drive level, level 0 first (convert degrees or units of pi).
Three entries only show the form:

```json
{"kind": "TABLE", "wavelength_nm": "532", "data_kind": "MEASURED", "source": "who measured it, how and when",
 "phase_rad": ["0", "0.0246", "0.0493"]}
```

## 2. The base Project

`base.json` holds the source at the table's wavelength and no modulator. With no Project yet, take the worked
case's source and planes: save
`[{"op": "remove_component", "instance_id": "SLM"}, {"op": "remove_optical_model", "model_id": "lcos"}]` as
`remove-slm.json`, then:

```
os-optics-kit cases copy slm-vortex-fourier --dest .
os-optics project update slm-vortex-fourier/project.json --ops remove-slm.json -o base.json
```

## 3. Place, run, check

Choose the profile of the device's grid and pitch (`modulator profiles`):

```
os-optics-kit modulator place base.json --instance-id SLM --profile lcos-phase-1920x1200-8um --pattern vortex --charge 5 --response measured_table.json --wavelength-nm 532 --out project.json
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
```

- With `--profile`, the file replaces the template's assumed responses: the placed model states the table's
  wavelength only (`device.supplied_response`, `quantization.response_in_model` true, recipe `"response": "model"`).
- A vortex gives `summary.focal_plane.shape` `RING`, a dark centre; a `SPOT` is not the vortex.
- With this base Project `project run` exits 2: the trace does not follow the light the device diffracts, so the
  power target stays undetermined; the analysis gives the field.
- Without `--reflectance R` (a measured one) absolute powers are only bounded. Grid, fill factor and polarization
  remain template assumptions: report them.

## Other cases

- Change the pattern: `set-pattern project.json --instance-id SLM --pattern KIND ... --response model
  --wavelength-nm 532`.
- Your own model: put the TABLE in its `phase_responses`; `place ... --model M.json --response model`.
- A catalog product (`--sku`) or an already placed model keeps its response: use `--response model`, or write another
  table's phases with `--content PHASE_RAD`.
