# Per-piece tolerance exchange

```
os-optics-kit export tolerance-report --tolerance A --pieces --out package-a
```

The input must be a grouped physical tolerance study with a complete plan and saved records. For a holdout,
also pass `--commitment seal.json --commitment-sha256 DIGEST` from `tools/compare/paired.md`. Use an output
directory outside the study. The report records the cohort, sample and input hashes. The loss log checksums
the three additional tables. Retain project files and full runs where recorded. A missing execution-time
`result_binding_sha256` means STUDY_UNVERIFIED. Older archives still support the ordinary report.

- `pieces.csv` maps each `sample_id` to `index_0` and `index_1` in original draw order, excluding the nominal.
  It carries the physical and request digests, as-built and compensated results, per-condition focus commands
  in mm, optical, mechanical, policy and joint verdicts. A blank verdict means the check was not requested.
  A requested check with unresolved evidence can be UNKNOWN.
- `perturbations.csv` gives each group, channel, standard variate, physical offset, nominal, actual value,
  limit, amplitude and unit. Each bound parameter names its element, manufacturing field and optional surface.
  The pose objects give design-space `position_mm`, `quaternion_wxyz` and, when available,
  `surface_vertex_z_mm` along the local element axis. Surface indices are local to the element, with both bases.
  Empty bindings remain in the loss log. These indices do not account for a vendor's object plane or merged surfaces.
- `measurements.csv` lists the recorded target measurements and each locked component in its original unit
  with the condition, distance, command, field, direction, frequency, value kind, rule, margin and decision
  where supplied. A diagnostic component has no acceptance vote.

For optional external readings, copy the matching rows of `pieces.csv`. Supply `sample_id`, `request_hash`,
`physical_sha256` and at least one of `index_0`, `index_1`. Fill `wizard_average` with a finite reading,
`wizard_unit` (use `1` for dimensionless), `wizard_criterion` with the measurement definition and
`wizard_outcome` with PASS, FAIL or UNKNOWN. Supply this table via `--wizard-trials trials.csv` and choose a
new output directory. Only join a trial that applied the exported vector to the same design. An independently
drawn wizard batch cannot be matched by trial number. The caller attests to the external measurement.
Unmatched pieces keep blank wizard columns. Wizard averages never enter the joint decision.
