# Frames and finite arrays

Geometry, tracing and image tests can be used separately. A placement answer can stop at the frames.
Use the user's declared coordinate frame. Give screen center, front and up, board center and normal, mirror-group
directions, the receiver and the observation direction. A relative angle leaves the laboratory pose free.

## Choose the geometry that fits the description

`os-optics-kit observe example layers --out Q.json` generates two separate families of parallel mirrors in
different depth intervals. Use `channels` instead for facing boundaries of one through opening. A drawing of
a roof element does not establish the opening, side, depth or layer order. If ambiguous, keep any alternatives
as separate editable assumptions. A thin ideal mapping can explain the principle without proving the performance
of any finite part.

In `Q.json`, edit `array`. Units are mm, degrees, nm and W. Inspect the actual generated fields. For example:

```json
{
  "kind":"layers","pitch_mm":0.8,"counts":[9,9],"depth_mm":0.9,
  "width_mm":0.03,"separation_mm":1.05,"reflectance":0.95,"back_reflectance":0.95,
  "board":{"center_mm":[0,0,0],"normal":[0,0,1],"up":[0,1,0]},
  "source":{"center_mm":[-3,-2.5,-5],"size_mm":[0.25,0.25],"sample_count":1024,
            "angular_law":"LAMBERTIAN","power_w":0.001,"wavelength_nm":550,"seed":7},
  "image":{"id":"IMG","size_mm":[8,8]}
}
```

For channels use `opening_mm` and `depth_mm`. The through opening has absorbing entrance and exit masks.
`reflectance` sets two orthogonal positive-edge walls and `back_reflectance` the opposite two. Zero absorbs
for an opaque face. Layer strips use separate faces when width is positive. Use `azimuth_deg` to orient groups.
`estimate Q.json` gives the cell and face budget. Tiling preserves cell IDs. Check `build Q.json --out P.json
--map M.json` for actual normals and sides. Use air-side reflective walls for light in an empty opening.
On a reflective FACET_SOLID choose OUTSIDE for air, INSIDE (default) for material or BOTH. A real substrate
needs its own media and propagation model.

## Position versus observation

For a plane-symmetric target with board point q and unit normal n, reflect each source point p by
p′ = p − 2 n dot(n,p−q). Keep transverse offsets. Map the four corners too. In this model the receiver defaults
to the reflected plane with a right-handed basis. A finite thickness can move the actual best sections.
Use an explicit target or measured receiver for other mappings. Never move the design to a preview centroid.

The board and source accept `normal` and `up` or a unit quaternion w,x,y,z. Omitted source normal points toward
the board center. A rigid `transform` moves the whole setup. Changing `azimuth_deg` turns the structure inside
its board. For a fixed horizontal source and tilted board specify both laboratory normals. Check dot products,
signed distances and clipping. Keep the source, image extent and viewing point on the intended sides.

Select the receiver by ID, including on Live (`?observation_id=ID`). Multiple planes can include baffles and
monitors. Distinguish placement, mapped reference, measured hits and framing. The 3D view displays sampled
paths. Use measurements for totals. Keep the native Project alongside any interactive illustration.
