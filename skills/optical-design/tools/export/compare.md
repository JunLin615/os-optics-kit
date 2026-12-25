# export compare: did the file keep the design?

`os-optics-kit export compare P.json FILE --out DIR [--configuration ID] [--file-configuration ID] [--lens ID]
[--tolerance-mm 0.000001] [--catalog C.json] [--overwrite]` reads FILE again and compares it with the Project it was
exported from. Run it before a hand-off, and on the file another program saved. An unchanged spot or MTF does not show
an unchanged solid: a lost flat rim keeps both.

## Inputs

- `P.json`: the source Project, or a run directory. Coaxial, as for `export zmx`.
- `FILE`: a `.zmx`, `.seq` or `.len` file, or a Project JSON made from the file. For a STEP lens run `cad import`
  first, then compare that Project with `--lens ID`: only this component is compared, without spacings and system.
- `--configuration` names the state of `P.json` that was exported.

## What is compared

Surfaces are matched in sequence; element names may change. Per surface: radius, conic, aspheric terms, clear
diameter, the diameter the curve ends at (`curved_diameter_mm`; a wider glass has a flat rim), mechanical diameter,
side wall, coating, diffractive phase, order and relief, and of the glass the index at the source's wavelengths (one
wavelength: F and C lines too) and absorption, scattering and thermal data. Between surfaces: centre thickness or air
gap, the smallest and edge thickness of the glass, the smallest air gap (across a stop too). For the system: stop,
aperture, wavelengths, fields, object, image, environment.

## Outputs

`DIR/comparison.json` and `DIR/comparison.md`. `findings` lists what is not equal:

- `DIFFERENT`: `source`, `reopened`, `difference`. A changed profile also gives `sag_difference_mm`, a changed wall the
  places of both minima. `order` findings name a missing, added or moved surface.
- `NOT_COMPARED`, with `reason`: only one side states it, or no search decides it.
- `WITHIN_TOLERANCE`: a length within `--tolerance-mm`, or a number within 1e-9 of itself.

`surfaces_cross` lists faces that cross on a side, also when both sides agree: `MATCH` says the file kept the design,
not that the lens can be made. `not_in_table` lists what a Project holds beside its surface table (targets, detector
data, mounts, a second spectrum): it is not compared and does not change the status. `not_stated` lists what neither
side states. `reader.warnings` holds what the Engine's reader said about FILE.

## Exit codes

- 0 `MATCH`. 1 `DIFFERENT`. 2 `INCOMPLETE`: nothing differs, something was not compared.
- 1 `REFUSED`: a side is no coaxial sequence (`refusals` names the component, such as a mirror).
- 4: an input error, such as a file the reader refuses, `CONFIGURATION_REQUIRED` or `ELEMENT_NOT_FOUND`.

## Limits

Both sides are read by the same Engine, so this does not show how another program reads the file. An r^2, conic or
aspheric term is compared by its number, whatever its size on the surface. For a tilted,
decentred or folded system run `dfx geometry` on both Projects.
