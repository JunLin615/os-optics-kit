# Compare saved image illumination

Use `report --radiometry FILE --disk-radius-mm R` for a circular image region. Repeat
`--radiometry` in design order, reference first. With run directories give one file per run in the
same order. The request hash and any embedded run identity must match the verified run.
Standalone reports retain the request hashes and file digests. Reading the files needs no trace.

## Make a small archive

Use an [Engine checkout](https://github.com/JunLin615/os-optics) with
`os_optics.results.radiometry`. For a saved run with monitor `image_plane`, put
`{"radii_mm":[0,1,2],"spectrum":[[546,1]]}` in `profile.json`. The Engine also saves
unavailable samples with their reasons and exits 2 when any sample is unavailable.

```bash
os-optics results radiometry run --monitor image_plane --request profile.json --out acceptance.json
os-optics-kit report run --radiometry acceptance.json --disk-radius-mm 2 --out light
```

For a self-contained example use a circular stop 2 mm in radius, 3 mm from the image plane.

```python
import json
from pathlib import Path
from os_optics.results.radiometry import relative_illumination

stop = {"surface_id": "stop", "geometry": "plane", "origin_mm": [0, 0, 0],
        "normal": [0, 0, 1], "aperture": {"shape": "circle", "radius_mm": 2},
        "interaction": {"kind": "aperture_stop"}}
image = {"observation_id": "image", "pose": {"position_mm": [0, 0, 3]}}
request = {"project": {"components": [{"instance_id": "lens", "surfaces": [stop]}],
                       "observations": [image]}}
result = relative_illumination(request, "image", radii_mm=[0, 1, 2, 3, 4], spectrum=[(546, 1)])
Path("stop.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
```

```bash
os-optics-kit report --radiometry stop.json --disk-radius-mm 4 --out light
```

## What to read

`report.json` holds `radiometry.profiles`. The corresponding Markdown tables show

- relative illumination in percent and its change in percentage points. The Engine combines
  spectral acceptance before dividing by its on-axis value. A missing, zero or unusable axis
  suppresses ratios.
- absolute acceptance at every sampled radius in sr, the irradiance per unit radiance on the
  extended image plane before detector response.
- the disk integral in mm²·sr. It integrates piecewise linear acceptance against 2πr dr.
  Its percent change and that of acceptance require a positive reference. A warning flags a
  rising edge/axis ratio alongside a falling integral.

The CLI summary counts affected designs in `diagnostics.warnings` under
`EDGE_RATIO_UP_DISK_INTEGRAL_DOWN`, `RADIOMETRY_DISK_UNAVAILABLE` and
`RADIOMETRY_RATIO_UNAVAILABLE`. Per-point reasons remain in the tables.

Match the observation, angular domain, hood, spectrum, pupil settings and radii across designs.
Use rotationally symmetric direct reverse-chord samples ending at R. Include the axis, an interior
radius and the edge. Any unusable acceptance blocks the total. A converged refinement delta beyond
tolerance or unknown basis kind invalidates the file.

Aggregate-only archives work. Otherwise each radius must cover the declared wavelengths and weights
exactly once. A failed line invalidates its point and integral. Line ratios use each wavelength's
own axis.

The radial grid difference uses alternate points with both endpoints retained.
The pupil difference integrates absolute refinement differences when available. Both are sampling
checks. Neither bounds unresolved features. Refine both grids before interpreting small changes.
