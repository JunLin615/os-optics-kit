# Catalog beam expander

[简体中文](README.zh-CN.md) · [Agent case sheet](CASE.md)

Two N-BK7 plano-convex lenses (50 and 100 mm focal lengths, 12.7 mm diameter) nearly double the waist radius
of a 780 nm Gaussian beam. At 152.841 mm separation, a 1 mm input waist gives **1.99622 mm** in standard air.

Catalog 2026-12-03.1 gives the N-BK7 index relative to air and takes wavelengths in air. We model the bench at
the reference 20 °C and 101325 Pa. In vacuum the larger glass-to-ambient index ratio makes both lenses stronger,
so their focal planes no longer coincide at this spacing. Changing only `environment.pressure_pa` to `0` gives
1.97410 mm (UNMET, run FAIL), below the unchanged 1.97616 mm lower limit.

![3D view: the source SRC, the catalog lenses L1 and L2 and the plane `output` with the traced beam](images/iso.png)

![Section through the lens axis: L1 focuses the beam, L2 collimates it, the plane `output` receives the expanded beam](images/section.png)

Both images are the engine's browser-free snapshots of a run of `project.json`:
`os-optics view run --no-browser --snapshot DIR` with `--views iso --size 960x540`, and again with
`--section ALL --frame=scene --size 1200x420`. In a kit checkout, `os-optics-kit cases images beam-expander`
re-renders exactly these views as recorded in `images.json`.

## Run it

Sync the release named in `expected.json` before running offline. A plain sync may fetch a different release.
Verification uses the stored case release even with `OPENSCI_CATALOG_CHECK_INTERVAL=0`. The material and
candidate queries use the active release. If another is active, select this one with
`os-optics catalog use 2026-12-03.1` before those queries.

```bash
os-optics-kit cases copy beam-expander --dest .
cd beam-expander
os-optics catalog sync --release 2026-12-03.1
os-optics-kit cases verify beam-expander
os-optics catalog material N-BK7 --at-nm 780 --thickness-mm 4.8
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results monitors run
```

## Results

| Target | Value | Bound | Assessment |
| --- | --- | --- | --- |
| `expanded_waist` | 1.99622 mm | 1.99612 mm ± 1 % | MET |

The base run completes with PASS on os-optics 0.19.0. At 780 nm, interpolation of the N-BK7 internal transmission
data gives bulk absorption of 0.000151424 mm⁻¹. The two center thicknesses total 4.8 mm, giving 99.9273 %
internal transmission before surface losses. From 1 mW input, the `output` monitor reports PASS with
**0.959898 mW traced**. Untraced reflections leave power `BOUNDED` (`power_complete: false`, upper bound
0.960318 mW).

## Swap a lens and restore collimation

The study files in `studies/` change the design by ID with `os-optics-kit edit` and `os-optics-kit sweep`:

| Step | Design | `expanded_waist` | Size targets |
| --- | --- | --- | --- |
| Swap L2 for a fused-silica lens, f = 100.3 mm | `swapped.json` | 1.4420 mm | FAIL |
| Sweep L2 along the beam, −1 … +2 mm, 12 samples | `l2-sweep/` | 0.7327 … 2.0099 mm | 5 PASS, 7 FAIL |
| Move L2 by the best shift, +0.54 mm | `final.json` | 1.99691 mm | PASS |

After the swap the waist misses the target, yet the 1/e² radius at the output plane is 2.0102 mm.
That radius (`output_beam_radius`) stays within tolerance throughout the sweep. A nearly collimated beam can
move its waist by metres while changing little at one plane. The +0.54 mm shift meets both size requirements,
but the replacement fused silica lacks bulk loss at 780 nm (`BULK_LOSS_NOT_ESTABLISHED`).
Output power and the final run's validation status remain UNKNOWN.
