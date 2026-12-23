# Fixed-plane imaging evidence

Use `os-optics-kit study imaging --help` for the portable stages. Write each output to a new file.

1. `import` the native Project or sequential file with a task profile and an exact installed public catalog.
   Check millimetres, group boundaries, sensor position, clear apertures and the physical stop.
2. `batch` binds a task, namespace, name and seed. Use `assemble` with no batch for nominal or with a
   zero-based unit for a manufactured assembly. Keep evaluator commitments out of search and calibration.
3. `request` binds one actual sensor shift in mm and one pupil density to an identified producer.
   Require incident-power weights and complex transfers on the same sensor. Preserve obstruction,
   numerical uncertainty, missing capability and execution failures separately.
4. Use `consume` to check one receipt. `focus` reads receipts named by request hash, compares adjacent
   densities and selects one setting per unit. Inspect the zero command, pass certainty, optimum
   certainty and exclusion coverage. A measured pass at one position does not establish an optimum.
5. Use `collect` with the design, nominal result and all unit files to replay each receipt. Run
   `compare` on directories of collected designs. Validate on fresh paired units. `qualify` checks
   that one nominal design also meets the required pass count.

A quick read, synthetic record or legacy per-line MTF cannot establish physical acceptance.
The acquisition side must provide the declared model. Never fill unsupported fields with a geometric proxy.
