# Fixed-plane imaging evidence

Use `os-optics-kit study imaging --help` for the portable stages. Each stage works alone. Write each output to a new file.
A profile needs only wavelengths, weights, fields, focal scale, frequency and pupil samples. Add limits, assembly errors,
travel, batches or grids only when the user asks for that operation. `docs/farema/optics-v0.4.json` and `optics-v0.3.json`
in the kit repository are examples of complete studies, not defaults. `evaluate` and `focus` exit 0 for a pass, 1 for a
missed limit, 2 undecided and 3 unsupported. All four are readings.

1. `import` the native Project or sequential file with a profile. Add an exact catalog version to compare glass data.
   Check millimetres, group boundaries, sensor position, clear apertures and the physical stop.
2. `assemble` with no batch gives the nominal lens. For manufactured units, `batch` binds a task, namespace, name and seed.
   Keep evaluator commitments out of search and calibration.
3. `request` binds one sensor shift in mm and one pupil density to an identified producer. Preserve obstruction, numerical
   uncertainty, missing capability and execution failures separately. `consume` checks one receipt.
4. `evaluate` decides one position and `focus` several, with `--n` or any `--shifts-mm`. Both read receipts named by request
   hash. One density gives `MEASURED` with convergence `NOT_CHECKED`: say so. Only agreeing densities give `CONVERGED`.
   Inspect the outcome, optimum certainty, undeclared limits and exclusion coverage.
5. `agreement` compares two densities, field sets or focus grids of one lens.
6. For a study, `collect` replays the design, nominal result and all unit files. `compare` checks nested focus grids on
   directories of collected designs. `qualify` checks the nominal design and the pass count.

With an Engine that has sensor imaging, `producer --revision SHA` identifies it and `measure REQUEST`, or `--measure` on
`evaluate` and `focus`, writes the missing receipts. Report `UNSUPPORTED` and unknown readings as they are.

A quick read, synthetic record or legacy per-line MTF cannot establish physical acceptance.
The acquisition side must provide the declared model. Never fill unsupported fields with a geometric proxy.
