# Nominal focus and working f-number

Use a centred, rotationally symmetric Project, with one physical circular
iris, one axial Gaussian source and a fixed image observation plane. Select the source by
`--source` when there are several. A `FINITE` system aperture with zero beam waist offset
places the object at the source origin. `--working-f` takes any straight design axis; the focus
table needs the source on design +Z (turn the Project with an `edit` `transform` first).

## One nominal shift per distance

```
os-optics-kit field-points objective.json --source SRC --plane sensor --out table --image-heights-mm 0,1,2 --objective IRIS,L --focus-range-mm=-0.1,2 --focus-distances-mm 100,1000,5000,inf --focus-shifts-mm auto,auto,auto,0 --working-f
```

- List all moving front components including the iris. Keep the fixed cover in a separate
  parallel-plate component. Travel in mm is positive toward the object. Each distance starts at
  the moved first optical vertex, excluding a preceding diaphragm. The observation plane stays put.
- Omit `--focus-shifts-mm` for all automatic. A number holds the supplied shift for every field.
  Automatic focus minimizes on-axis geometric RMS radius. The Engine aims equal-area physical
  stop rings (`--focus-rings`, default 32) per line. Line powers weight the mean square.
  The ray intercepts and slopes predict a stationary point. Fresh traces verify the centre
  and both sides (`--focus-check-mm`, default 0.001) against the two-sided quadratic fit.
- Read `focus-table.json` for each `nominal.focus_mm`, RMS and checks, the travel span and
  links to the positioned Project and field report. All requested real heights are re-aimed
  in one state per distance. Tolerance compensation stays separate. A clipped ring, failed
  check, missing field or out-of-travel solution leaves the table `INCOMPLETE` (exit 2).
  This tests geometric focus, without mechanical clearance certification.
- At a finite point with zero waist offset, the Gaussian imaging grid launches parallel
  rays. Read `nominal.rms_radius_mm` for the physical pupil. Requested MTF is unavailable
  (`FINITE_PUPIL_REQUIRED`) and the table is incomplete.

## Separate aperture readings

`--working-f` also works on a single Project. At the chief wavelength `working_f` in
`field-points.json` gives EFL divided by the projected stop diameter and, separately,
`marginal.working_f_number` from 1/(2 image-space NA). Both Y semi-diameters are traced
to two paraxial pupil radii and refined at the first transmission boundary. Sampled holes,
disagreeing edges or missing brackets leave the measurement unresolved. Sampling can miss
narrow obstructions. `field_domain.samples` pairs measured angle, image height and CRA.
At infinity compare the rear focal plane (`distortion_pct`) and the sensor
(`image_plane_distortion_pct`, includes defocus) to EFL tan(angle).
Maximum angle and height describe the sampled fields only. Use `in_aperture_max_*` for
the subset inside the declared active area.

For an archived axial operand add `--efno-csv rim.csv --efno-version VERSION
--prescription-sha256 DIGEST --efno-wave-index 1 --efno-field-index 1`. State the external
line and field mapping and the original prescription digest. A zero wave index leaves
wavelength unspecified. The reader matches distance and shift (zero for a standalone
Project), keeps every requested sampling and any available readback, and gives successive
differences. A missing readback leaves sampling unverified. These external values never
replace the traced rim.
