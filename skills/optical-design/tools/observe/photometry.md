# Measure brightness in a specified window

Use `os-optics-kit observe example photometry --out Q.json` for an editable monochromatic example and
`os-optics-kit observe run Q.json --out R.json` for its finite-window estimates. The measurement can join
any other checks. Give the source's spectral and angular model, area and scale, and define the observer.
A missing position permits a *conditional* direction window or a map of several windows.

## Emitted power from luminance

For a spatially uniform rectangular, one-sided Lambertian source, flux in lumens is π × area in m² ×
luminance in cd/m². `os-optics-kit observe source lamp.json --out weights.json` takes this input shape:

```json
{
  "size_mm":[4,3], "luminance_cd_m2":800,
  "calibration":"two illustrative radiant bins",
  "spectrum":[
    {"wavelength_nm":510,"relative_power":2,"efficacy_lm_W":350},
    {"wavelength_nm":600,"relative_power":1,"efficacy_lm_W":430}
  ]
}
```

Supply measured or explicitly assumed radiant band integrals and luminous responses for the actual wavelengths.
A color name alone leaves the spectrum open. Keep assumed spectra labeled. Merge the output `source` into
`array.source` with the chosen pose, sample_count and seed. First remove any previous `power_w`,
`wavelength_nm` and `spectral_lines`. Keep these data consistent if the size or luminance changes.
Copy output `photometry` to the views check's `options.photometry`. The launched watts already include
spectral weights. Applying them twice would change the spectrum.

## Received brightness

Choose a `region_mm` [u0,v0,u1,v1] on the receiver in mm. Use a cone about a unit propagation direction
or a slope rectangle. For an angular band use a `cone` with `inner_half_angle_deg` and `half_angle_deg`.
A positive inner edge is excluded and the outer edge included. Read the band flux and luminance directly.
A local slope example in `options.views` is
`[{"id":"sample","kind":"slopes","coordinates":"local","side":"positive","bounds":[-0.1,-0.1,0.1,0.1]}]`.
For a finite pupil or camera supply `photometry.quadrature`, e.g. [8,4,16] for receiver grid, radial
and angular subdivisions. Refine separately if needed. Report the region, solid angle and projected
solid angle. Clipping by the receiver, intervening optics and absorption affect scope.

Read the individual view's `photometry.luminance_cd_m2` for total and `main_luminance_cd_m2` for a
declared `main_classes` subset. Both use lumens divided by ∫∫|n·d| dΩ dA. Illumination in lux and
radiometric power in W answer different questions. Counts, effective samples, sparse or unresolved paths
and variation with seed affect interpretation. Reusing one launch across spectral lines gives one spatial
sample. Keep roughness, spectral response and scatter assumptions explicit.

## Optional sampling checks

To assess a decision, choose any subset of `options.sampling_policy` on the views check. Example values
`{"min_samples":30,"min_effective_samples":20,"max_half_relative_difference":0.15}` are illustrative.
Inspect `quality.sampling_policy` on each view for total and main separately. The last test compares the
absolute difference of the first-half estimate and the full estimate to full power. It can be undecided.
This diagnostic is sensitive to sample order and cannot establish convergence. Reuse existing evidence.
Changing a sampling threshold never adds rays. With very few pupil hits, state the count and treat
brightness as uncertain. An empty window can reflect insufficient sampling.
