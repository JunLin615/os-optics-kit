# Review an infrared prescription

Retain the as-drawn architecture, joints, stops, windows and permitted adjustments. For sequential .zmx, .seq or .len files use `os-optics-kit skills show import-prescription`; review the import diagnostics. For a native Project, inspect the entered geometry by component ID:

```sh
os-optics-kit edit project.json --describe --ids L3
os-optics project check project.json
```

Read the sag equation, coordinate and sag signs, radius or curvature, conic, powers, units, normalization radius and clear aperture. Map by power and units. If a source series starts at r², its first coefficient cannot be placed into an A4-first slot. A rotational quadratic satisfies r² = x² + y². With terms normalized by radius r0, each of the x² and y² coefficients must carry the corresponding r0² scale. Check that the target surface supports that combination.

Compare sag at several radii and azimuths across the aperture. Check source table values to their rounding precision. For an approximation report the residual against the actual form-error allocation. Re-fitting the curvature also changes higher orders. For radius bounds on one side of zero, invert both endpoints and reorder them to obtain curvature bounds. A tolerance interval alone specifies no sampling distribution.

When the task includes an imaging requirement, check the specified field, frequency, band, focus and temperature. Use `os-optics-kit skills show mtf` for per-line MTF and inspect curve status and convergence. A per-line result alone cannot establish a polychromatic requirement. Include sensitivities and tolerances when the question concerns assembly variation or yield.
