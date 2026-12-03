# Focus across temperature

Read the working and reference temperatures, band, fields, fixed image plane, focus criterion and permitted adjustments. Check the temperature-dependent index model or dn/dT for its valid grade, band, reference temperature and range. Include relevant lens expansion, housing and spacer lengths, CTEs, mounting datums and constraints.

Prepare comparable Projects at the temperatures of interest, with both the optical environment and the geometry set for that state. For free uniform expansion, ΔL ≈ α L ΔT gives a first-order change. Check constraints and gradients before applying it to an assembly.

```sh
os-optics project run nominal.json --out-dir run-nominal
os-optics project run hot.json --out-dir run-hot
os-optics-kit compare run-nominal run-hot --labels nominal,hot
```

Compare focus relative to the same datum. For imaging, evaluate the specified field metric through focus and at the fixed detector plane. Keep a specified MTF frequency and threshold. Use a beam waist for a beam-waist requirement.

Report unadjusted drift. If focus movement is allowed, give required travel, available travel and residual performance. A one-time assembly trim sets reference focus. Passive compensation and in-service refocus each need a physical mechanism. When only part of the thermal model is known, identify the calculated contribution and what additional inputs would establish whole-system performance.
