---
name: mtf
description: Read tangential and sagittal optical MTF from an imaging analysis. Export individual spectral lines and optional polychromatic results, complex OTFs, grid differences and refusal reasons.
version: 0.2.0
command: os-optics-kit mtf
requires: os-optics>=0.19,<0.20; os-optics-kit[plot] for figures
kind: tool
---

# mtf

## When to use

- Export optical MTF by field and wavelength or read an Engine spectral sum.
- Replay a saved `os-optics results imaging` JSON without rerunning the Engine.

## When not to use

- Measured slanted-edge SFR uses `sfr`. Optical MTF excludes pixel aperture and sampling.
- Use `optimize` for MTF constraints, `field-points` for turned sources and
  `os-optics results imaging` for PSF maps and encircled energy.

## Inputs

- `RUN --monitor PLANE --out DIR` runs one analysis. Add `--configuration ID` for configurations.
  In `--request FILE` set `fields` and `frequencies_cyc_per_mm` for comparable samples.
  Otherwise each line gets its own axis and clipped fields are excluded.
- Set `"polychromatic": true` in the request for a spectral sum. Positive `spectral_weights` follow
  `wavelengths_nm` in order and default to relative source powers.
- `--imaging FILE --out DIR [--run RUN]` replays a saved analysis. `--run` checks its identity.
- `--no-figures` needs no matplotlib. Other options include `--theme presentation|report|FILE`,
  `--set language=zh-CN` and `--overwrite`.

## Outputs

- `mtf.csv` has one row per line, direction and frequency. Status accompanies
  `mtf`, `diffraction_limited_mtf` and `geometric_mtf`. Use `os_optics_kit.mtf.read_csv`.
- `mtf.json` holds identity, curves, image points and `not_analysed` reasons.
  `path_differs` on stdout lists lines whose chief ray misses an element of the on-axis path
  (`chief_ray_path` names it). Their MTF is not a field of the lens.
  `SRC#poly` has no single wavelength. Its entry adds the `spectrum`, reference line,
  signed `otf` pairs, `sampling` and per-frequency `absolute_difference` when available.
- `mtf-<source>-<index>.png` uses dashed lines for a single line's diffraction
  limit or a spectral sum's coarse grid. `imaging.json` is saved in RUN mode.
- Exit 0 for `COMPLETED`, 2 for `INCOMPLETE` with files written, 4 on refusal.
  `NOT_CONVERGED` keeps values. A request with `convergence` false is not checked
  (`counts.convergence_not_checked_curves`). `BEYOND_NYQUIST` and refused samples leave empty cells.

## Minimal example

```
os-optics project run project.json --out-dir run
os-optics-kit mtf run --monitor image_plane --request imaging-request.json --out mtf
os-optics-kit mtf --imaging mtf/imaging.json --run run --out mtf-zh --set language=zh-CN
```

## Limits

- Single-line MTF(0) is the light share inside its PSF window. A spectral sum uses each line's
  complex OTF normalized at zero frequency on a shared plane. Never average MTF magnitudes.
- In an optimization constraint, choose `quantity_id` such as `SRC#poly.mtf_tangential` for
  the sum. A source id alone still selects individual lines.
- The image plane is normal to the reference axis. On axis, tangential is its u axis.
- Fast lenses need a dense `launch_grid`. Check `converged` and `PUPIL_UNDERSAMPLED`.

## Version

0.2.0 (os-optics-kit 0.10.0) adds spectral sums, complex OTFs and launch-grid comparisons.

0.1.0 (os-optics-kit 0.6.0): first version, verified with os-optics 0.14.0.
