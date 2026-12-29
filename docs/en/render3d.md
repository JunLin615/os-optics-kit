# Inspect a lens and its mount with OS Render

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/render3d.md)

Use `render3d` to follow a recorded ray into a baffle, check the revised bore at the same camera,
or light a glass assembly for a product still. The command runs a separate local
[OS Render](https://github.com/JunLin615/os-render) process. Existing [Viewer](viewer.md) sessions,
browser figures and optical calculations are independent.

**Export only with permission.** Requests contain actual design meshes and can include CAD, paths
and comparison data. Keep them local. Use trusted inputs and executables, a fresh output directory
outside the run and `--allow-export` only when authorized for all inputs. Restricted previews remain
restricted. After a change, rerun the affected trace or mechanical check. Never mix observations
and reports from different revisions.

## Set up from source

Start beside current [Engine](https://github.com/JunLin615/os-optics),
[Kit](https://github.com/JunLin615/os-optics-kit) and OS Render checkouts. If you already have
the tools, set `renderer` to the local executable and put Engine and Kit on PATH in this shell.
You can also pass the renderer environment's Python executable. Omit `[studio]` for CPU inspection alone.

Linux

```sh
python3.12 -m venv .opt
python3.12 -m venv .render
.opt/bin/python -m pip install ./os-optics ./os-optics-kit
.render/bin/python -m pip install "./os-render[studio]"
export PATH="$PWD/.opt/bin:$PATH"
renderer=.render/bin/os-render
"$renderer" doctor --device cpu
```

Windows x64 · PowerShell

```powershell
py -3.12 -m venv .opt
py -3.12 -m venv .render
.\.opt\Scripts\python.exe -m pip install ./os-optics ./os-optics-kit
.\.render\Scripts\python.exe -m pip install "./os-render[studio]"
$env:Path = "$(Resolve-Path .\.opt\Scripts);$env:Path"
$renderer = '.\.render\Scripts\os-render.exe'
& $renderer doctor --device cpu
```

## Inspect the five-element asphere

Run each line separately in either shell. The [example](../../cases/aspheric-lens/README.md) run
completes with exit 1 because three spot targets at 25° are unmet. Preserve that result.

```sh
os-optics project run os-optics-kit/cases/aspheric-lens/project.json --out-dir lens-run
os-optics-kit render3d lens-run --out lens-section --allow-export --renderer "$renderer" --style section --rays viewer --size 960x540
os-optics-kit render3d lens-run --out lens-still --allow-export --renderer "$renderer" --style product --device cpu --spp 64 --size 960x540
```

Open `lens-section/overlay.png` and `lens-still/product.png`. Follow the nine field and
wavelength sources through the five lenses. The stop and observation plane are edge-on here.
Use the default engineering view to inspect them. Find the four
aspheric profiles in `objects.json`. S1, S3, S9, S10 map to `L1-S1`, `L2-S1`, `L5-S1`, `L5-S2`.
For exact prescription profiles, use
`os-optics view lens-run --no-browser --snapshot profiles --section ALL`. The rendered section
clips the tessellation across the whole scene and leaves patches uncapped.

Raise the sample count for a smoother still. Inspect the same silhouette in a registered
engineering view with the sources and observation plane hidden. Picks follow straight
camera rays even when Studio shows a reflection.

```sh
os-optics-kit render3d lens-run --out glass --allow-export --renderer "$renderer" --style product --size 1080x608 --spp 160
os-optics-kit render3d lens-run --out registered --allow-export --renderer "$renderer" --camera-from glass --only AS --rays none
```

## Compare two baffles

Generate `demo`, `narrow` and `open` with the [mechanical example](mechanical.md) and its separate
OS Mech environment. Keep the existing `.opt` environment. Use
`--view --allow-export` on both checks to retain each observation.
The narrow check deliberately exits 1.

```sh
os-optics-kit render3d demo/run --mechanical narrow --out first --allow-export --renderer "$renderer" --style section --rays checked --path 'beam#0/96'
os-optics-kit render3d demo/run --mechanical open --out second --allow-export --renderer "$renderer" --style section --rays checked --path 'beam#0/96' --compare first
os-optics-kit render3d demo/run --mechanical open --out hardware --allow-export --renderer "$renderer" --style product --device cpu --spp 64
```

In `first/overlay.png` the highlighted interval on segment 2 crosses about **2.414756 mm** of
baffle material. In `second/overlay.png` that same sample clears the wider bore. `--compare`
reuses the camera and size. See `second/comparison/diff.png` for changes to the base frames.
Read the solid measurements
in `narrow/report.json` and `open/report.json`. The wider bore reduces blocked samples from
36/97 to 0/97. At the travel endpoint all 97 still clear, yet each screw interferes by about
5.4331 mm³. To render that pose, rerun its check with a new output and `--view --allow-export`.

## Select a surface or segment

Use **original image pixels** with (0, 0) at the upper left. `--layer frame` queries the
engineering mesh even under a ray. `--layer paths` queries the projected paths. `--layer clips`
queries the measured intervals where available. Pick inside a segment, away from marker halos.

```sh
os-optics-kit render3d pick first 532 336 --renderer "$renderer" --layer clips
os-optics-kit render3d pick first 532 295 --renderer "$renderer" --layer frame
os-optics-kit render3d pick lens-section 624 325 --renderer "$renderer" --layer frame
```

The first pick should hit the interval. The second selects the baffle bore. The third can return
`ambiguous` (exit 3) with transparent `L5-S1` among the candidates. A miss exits 1.
Save the unique mechanical selection from the second command as UTF-8 JSON in `pick.json`. Use
`os-optics-kit mechanical pick demo/before.json narrow pick.json --mech PATH` with your OS Mech
executable. Check for `ok` before using the CAD point and normal. A seam can give an ambiguous
hit or an unknown CAD result. Preserve the uncertainty.

From Python in the Kit environment, locate a pixel directly from the measured layer.

```python
import os
import numpy as np
from os_optics_kit.render3d import render, pick

exe = ".render/Scripts/os-render.exe" if os.name == "nt" else ".render/bin/os-render"
manifest = render("demo/run", mechanical="narrow", out="detail", allow_export=True,
                  style="section", rays="checked", paths=("beam#0/96",), renderer=exe)
pixels = np.argwhere(np.load("detail/clips/segment.npy", allow_pickle=False) >= 0)
y, x = map(int, pixels[len(pixels) // 2])
print(x, y, pick("detail", x, y, layer="clips", renderer=exe))
```

- `render.json` records provenance, camera, size and actual backend. Keep the output directory
  intact. `objects.json` links mesh IDs to parts, members, surfaces and instances. Use frame-local
  indices in `frame/object.npy` with `frame/frame.json` to find those IDs. Read arrays at `[y,x]`.
  Depth is along the camera forward axis in mm. World points use right-handed DESIGN mm, +Z up.
- `paths/rows.json` and `clips/rows.json` map ranges (`first`, `count`) to recorded IDs.
  `clips/entries.json` locates the entry markers. The overlay projects finite samples through
  occluders so internal paths stay visible. Neither overlap nor brightness measures obstruction or power.

- Skip background index −1. Renderer requests and any `meshes/` arrays contain exported
  geometry. Keep the whole directory private, including the map of hidden objects.

## Compose a view

- `engineering` uses transparent optics. `section` defaults to `path_horizontal`. Move the
  plane toward the camera with `--offset 1` (mm). Use `--view front` or `--angles 60 24`
  (degrees from the beam axis and elevation), `--focus mech/part/baffle`, `--zoom 1.5`
  or `--perspective`. Use `--camera-from first` to reuse framing without computing differences.
- Repeat `--hide` or `--only` with IDs from the object map (mesh, surface, member, part or kind).
  Use `--rays chief` to reduce clutter, `viewer` for displayed chief and pupil samples,
  `checked` for measured paths or `none` for bare geometry.
- Add `--roll -15` to `--angles 132 79` to turn the picture 15° counterclockwise. Roll requires
  both angles. Reuse the resolved camera with `--camera-from` to inspect geometry in an engineering frame.

## Studio lighting and display

For `--style product`, choose `--preset precision` (default, strong rim lighting),
`product` (warmer key and brighter fill for dark metal) or `science` (bright, low contrast).
Try this view of both screws using the open bore check.

```sh
os-optics-kit render3d demo/run --mechanical open --out mount --allow-export --renderer "$renderer" --style product --preset product --angles 132 79 --roll -15 --perspective --denoise none --spp 32
```

| Display option | Image returned in `image` |
|---|---|
| `--denoise kit` (default) | Kit smooths a copy in `product.png`. OS Render's RGB remains available in `frame/rgb.png`. |
| `--denoise none` | `frame/rgb.png` directly, without denoising. |
| `--denoise optix` | OS Render's denoised `frame/rgb.png` directly. Requires explicit `--device cuda`. |

Python accepts the same options, e.g. `preset="product", angles=(132, 79), roll=-15, perspective=True, denoise="none"`.
The saved RGB is a tone-mapped illustration with approximate glass interfaces (nominal index, 1.5 if missing).
Denoising affects display pixels only. It cannot establish optical performance or change the trace.
Comparisons use the renderer's frame before any Kit smoothing. Match lighting and denoising when comparing designs.

## Optional Studio CUDA on Windows

```powershell
& $renderer doctor --device cuda
os-optics-kit render3d lens-run --out lens-cuda --allow-export --renderer "$renderer" --style product --device cuda --denoise optix --vram-mb 2048 --size 1920x1080 --spp 128
```

CPU is the default. `auto` allows fallback without OptiX. An OptiX request fails unless OS Render
confirms `backend=cuda-studio`, no fallback and `studio_plan.denoiser=optix` in `frame/frame.json`.
Read `backend` and `fallback` before reporting which ran. `--memory-mb` (host) and
`--vram-mb` (GPU) are estimates. Reduce resolution or samples per pixel (`--spp`) if needed.
Engineering and section frames support up to 4,000,000 pixels and product stills up to 16,777,216.
Agents can read `os-optics-kit skills show render3d`.
