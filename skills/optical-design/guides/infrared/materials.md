# Material and element choices

For a new MWIR or LWIR design, start by considering air-spaced singlets. Check how each element or group contributes to field correction, pupil placement, zoom, focus or environmental protection. Weak power can coexist with a significant correction. Compare a bonded or cemented assembly when its qualified joint, spectral transmission, temperature range and assembly tolerances fit the system. Retain the specified construction when reading an existing prescription.

Look up the exact grade and source conditions. Check wavelength convention, temperature, thickness, finish and whether the measured quantity includes surfaces. Keep the as-drawn glass distinct from any substitution.

- A measured refractive index at one wavelength supports a line calculation. Chromatic work needs dispersion over the design band.
- Thermal refraction needs a suitable temperature law or supported thermo-optic data. Include mechanical expansion for a system focus prediction.
- For throughput, check bulk loss, face treatment and the applicable band independently. A coated window measurement includes its faces. For material heating, identify which part of the incident power is absorbed.
- If data for one quantity are missing, carry on with the quantities supported by the grade. Offer applicable bounds or explicit estimates for the open quantity.

```sh
os-optics catalog status
os-optics catalog materials --covers-nm 8000 12000
os-optics catalog budget-options Ge --band-nm 8000 12000
```

Record the material ID or grade, source conditions, evidenced quantities and the implications of substituting a material or skipping its optional loss evidence. Follow `guides/infrared/budget.md` to apply a choice to a component.
