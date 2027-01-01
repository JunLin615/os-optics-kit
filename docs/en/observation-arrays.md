# Finite mirror arrays and off-axis receivers

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/observation-arrays.md)

Start with the operation that answers the question. All four Python calls below work without importing the Engine.
The examples use illustrative dimensions and power. They do not predict the performance of a particular device.

| Question | Operation | Result |
| --- | --- | --- |
| Where should I put the screen? | `array_frames(spec)` | Poses, signed normals, corners and a geometric reference |
| How many cells might I have to compile? | `array_estimate(spec)` | Upper counts before clipping, without enumerating the cells |
| How can I start from a complete specification? | `array_example("layers")` or `array_example("channels")` | A fresh, editable input |
| How do I build and label finite optical surfaces? | `build_array(spec)` | A native Project and its separate identity and geometry maps |

Use `os-optics-kit observe example layers --out request.json` to obtain a request including editable measurements.
In a fresh directory, `os-optics-kit observe build request.json --out project.json --map surfaces.json` writes only
the Project and map. The same build command accepts the bare specification, the value under `array` in the request.
Select any subsequent measurements independently. Building does not trace light or set a performance threshold.

## Place the board and emitter

Lengths are in mm and angles in degrees. With the horizontal source and inclined board below, the source center
reflects to (20, 0, 0) mm. This calculation needs no lattice, wavelength, viewer position or focal length.

```python
from os_optics_kit.observation.arrays import array_frames

frames = array_frames({
    "board": {"center_mm": [0, 0, 0], "normal": [1, 0, 1], "up": [0, 1, 0]},
    "source": {"center_mm": [0, 0, -20], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [8, 6]},
})
print(frames["reference"]["center_mm"], frames["reference"]["corners_mm"])
```

Each plane has a laboratory `center_mm`, unit `normal`, horizontal `u` and vertical `v`, with `u × v = normal`.
Provide a normal and optional up direction, or `quaternion_wxyz`. Up is projected into the plane. The default
board is centered at the origin with normal +Z and up +Y. The source faces the board center by default, with
board +v as up. Specify both directions to keep a screen fixed while tilting the board. A plane's `size_mm`
is its full width and height. The corner order is (−u,−v), (+u,−v), (+u,+v), (−u,+v).

For a source point p and a board through q with unit normal n, the reference is p′ = p − 2n[n·(p−q)].
Both source tangents reflect. Their cross product gives the reference normal. Use `mirror_point(p, board)` for
other points. Finite depths, layer spacing and clipping can shift the actual image. An independent `image`
object overrides any receiver pose or size. The default receiver uses the reference pose and the larger
source or board extent on each axis. Set `image` to JSON `null` to omit it. The reference remains available.
Compare the corner projections `board_z_range_mm` with the built board's axial range `z_range_mm` to locate a
window that might extend into the assembly.

The top-level `transform` moves every frame, member and baffle together, with an active `quaternion_wxyz`
rotation about the laboratory origin followed by `position_mm` translation. Top-level `azimuth_deg` rotates
only the lattice around the board normal. Its sign follows the right-hand rule. Read the nominal directions
and face actions under `frames.board.lattice` even before building. The receiver remains fixed during this turn.

## Choose an optical construction

### Independent strips

```python
from os_optics_kit.observation.arrays import array_example, build_array

spec = array_example("layers")
spec.update(order="YX", azimuth_deg=15, reflectance=[0.91, 0.95])
spec["overrides"] = {"X[3]": {"width_mm": 0.04, "back_reflectance": 0.2}}
model = build_array(spec)
print(model["group_planes"]["X"], model["frames"]["image"])
print(model["members"]["X[3]"]["surface_ids"])
```

In the crossed shorthand, `counts` gives the numbers of X and Y strips, respectively. For `pitch_mm`, `depth_mm`,
`length_mm` and `width_mm`, a scalar applies to both groups and a pair sets X and Y separately. Pitch is measured
across the strips, depth along the board normal and length along the strips. Length defaults to the opposite
group's count times its pitch. The two entries of `offset_mm` shift each group along its pitch direction.
The board clips the result to its own rectangle. Without `board.size_mm`, that rectangle spans the two counts
times their pitches before rotation.

For signed center spacing `separation_mm = d`, the X and Y centers lie at board z = −d/2 and +d/2.
Alternatively, give `gap_mm` as the clear axial gap. Set `order` to `XY` or `YX` with an unsigned spacing or gap.
Positive `width_mm` gives a slat with separate front and back faces, black ends and black caps.
The default width of zero uses one optical sheet. For that sheet only, the positive width of the native
drawing box is 1% of the smaller of pitch and depth.

For arbitrary stacks use `board.size_mm` and an explicit `layers` list. Each group has its own angle relative
to the lattice, center height `z_mm`, and optional length, defaulting to the board diagonal. One group is enough.
The following input deliberately supplies no emitter or observation.

```python
from os_optics_kit.observation.arrays import build_array

model = build_array({
    "kind": "layers", "board": {"size_mm": [12, 8]},
    "layers": [
        {"id": "A", "count": 9, "pitch_mm": 1, "depth_mm": 0.4, "width_mm": 0.03, "z_mm": -0.5},
        {"id": "B", "count": 7, "pitch_mm": 1, "depth_mm": 0.5, "z_mm": 0.5,
         "azimuth_deg": 70, "reflectance": 0.2, "transmittance": 0.7},
    ],
})
print(model["groups"].keys(), model["estimate"]["clipped_count"])
```

### Channels through one carrier

```python
from os_optics_kit.observation.arrays import array_estimate, array_example, build_array

print(array_estimate({"kind": "channels", "counts": [39, 44]}))
spec = array_example("channels")
spec["overrides"] = {"C[2,3]": {"opening_mm": [0.6, 0.5], "opening_offset_mm": [0.02, 0.01]}}
model = build_array(spec)
cell = model["members"]["C[2,3]"]
for sid, face in zip(cell["surface_ids"], model["face_sets"][cell["face_set_id"]]):
    print(sid, face["role"], face["normal"], face["positive"])
```

Set `counts`, `pitch_mm`, `opening_mm` and one shared `depth_mm`. The vector `offset_mm` shifts the grid.
The vector `opening_offset_mm` shifts an opening within its cell. The opening must lie strictly inside the cell.
Black entrance and exit films extend to the pitch boundaries, including tile seams. Their openings and
wall lengths are clipped against the board. A clipped opening uses its true polygonal area.
The native drawing boxes locate the wall sections. The tile envelopes span the films. The boxes are
layout proxies, so a mechanical clearance check needs a separate representation of the actual carrier.

Exposed outer edges are black by default. Set `seal_edges` to `false` to omit that treatment. A corner cut can
require more than the native 16 surfaces per member. The remaining black edge segments then become finite
absorbing baffles. See `edge_baffle_ids` on that member and `estimate.extra_edge_baffles` for their count.

### Side, response and identity

The group +u direction is the direction of increasing pitch index. The front normal is −u and the back
normal is +u. In a channel these labels name the walls at the positive and negative edges of the opening,
respectively, both facing the air inside. In a slat they name the two outward faces. For a sheet they name
the two incident sides of one plane.

* Use `reflectance`, `transmittance`, `back_reflectance` and `back_transmittance` for incident power fractions.
  A pair assigns X and Y in the crossed and channel shorthands. The remainder 1 − R − T is absorbed.
  R = 1 gives an ideal mirror, R = T = 0 a black coating. A specified positive T defaults R to zero.
* The front defaults to an ideal mirror. The opposite wall of a channel defaults to black.
  The back of a strip copies the front unless separately specified. A transmitting zero-width sheet
  uses one reciprocal R,T pair. A finite-width slat has two interfaces. A single one-sided mirror blocks
  reverse incidence. The map records `positive` and `negative` relative to the actual surface normal.
* These are geometric surfaces in air with angle- and polarization-independent fractions. Model refraction,
  total internal reflection, dispersion, polarization, diffraction or scatter separately when needed.
  Specify the declared band using `valid_band_nm` [low, high]. The example response covers 400–700 nm.
  Without an explicit band, the builder extends that illustrative interval to include supplied source lines.
* Use zero-based logical ids such as `X[3]`, `A[0]` or `C[column,row]` in `overrides`. A strip can override
  width, length, depth, offset, height and face responses. A cell can override opening size, opening offset
  and face responses. Each override replaces the named setting on that member.
* `groups` maps each family to physical Engine surface ids. It excludes the black caps and edges.
  `members` preserves logical ids across packing changes. Join `surface_ids` to their `face_sets` entry in order.
  Face `center_offset_mm` is a laboratory vector from the member center. Use the map saved with the same
  Project. A new packing can change native ids.

## Specify light and receivers

The optional `source` has id `SRC` by default. Omit `size_mm` for a small-square point approximation
(0.0001 mm on each side). Defaults are 550 nm, 0.001 W, Lambertian emission into the forward hemisphere,
1024 samples and seed 0. Set `sample_count` to a power of two from 16 to 65536. Supply `spectral_lines`
as two or more distinct `wavelength_nm`, `power_w` pairs in place of the single line. The samples are
shared across wavelengths. Each line carries its own power.

The supported `angular_law` values are `LAMBERTIAN`, `ISOTROPIC`, `COLLIMATED`, `UNIFORM_CONE`
(with `cone_half_angle_deg`) and `COSINE_POWER` (with `cosine_power_exponent`). A cone changes the
emission law. Its power refers to that cone. Optional `values` give a nonnegative relative map,
constant per cell, with up to 256 rows and 256 columns. Row zero starts at negative v, column zero at negative u.
Add distinct point probes or screens in `additional_sources`, each with its own `id`.
The primary source defines the default reference. `source_frames` includes every emitter by id.

The receiver id defaults to `IMG`. Add independent planes under `monitors`, with `id`, `center_mm`, optional
pose, size, `acceptance_half_angle_deg` and `absorbing`. A monitor without size is infinite.
A `baffles` entry needs a finite size and absorbs on its active area. Never sum repeated nonabsorbing
crossings as if they were independent energy. The optional `targets` and `compute_budget` use native fields.

## Estimate work and preserve evidence

A member array contains up to 256 cells. `tile_limit` can reduce that number. Variations and clipped edges
can require extra tiles. The built `estimate` includes requested, clipped and dropped counts, open area for
channels, physical surfaces, candidate solid pairs and spectral launches. The crossing payload estimate
assumes one crossing per launch per plane. It excludes the scene, solid checks, branches, histories and object
overhead. Time and peak memory depend on the geometry and Engine. Test a small region when budgeting.
Keep the original parameters, Project, maps and selected evidence together. No simulation result is implied
by a successful build.
