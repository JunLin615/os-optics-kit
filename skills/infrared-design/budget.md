# Select or skip a throughput budget

Start from the observable: direct internal transmission through a material, external transmission of a finished window, or power on a particular monitor. Record source spectrum, polarization or incidence where relevant, path length, surface treatment and target. Compare the same wavelength basis and observable.

Discover by material and vacuum band (nm). A hit may cover only part of the requested band or a few measured wavelengths. Inspect the grade, spectral scope, conditions, statistic, relation and source. Confirm applicability to the actual component. A listed point gives no bound between rows. A manufacturer's original full-band average is a component statistic, not a per-line guarantee.

For example, for a Ge window with instance ID W1, catalog material ID CRYSTRAN_GE, a 4000 nm source line and the matching reference-specimen assumption, make two copies of the same Project:

```sh
os-optics catalog budget-options Ge --band-nm 4000 4000
os-optics project budget-option base.json --component W1 --material CRYSTRAN_GE --band-nm 4000 4000 --select ge-kaji-attenuation -o selected.json
os-optics project budget-option selected.json --component W1 --material CRYSTRAN_GE --band-nm 4000 4000 --skip -o skipped.json
os-optics project run selected.json --out-dir run-selected --status-contract execution
os-optics project run skipped.json --out-dir run-skipped --status-contract execution
os-optics results power-budget run-selected
os-optics results targets run-selected
os-optics results power-budget run-skipped
os-optics results targets run-skipped
```

Discovery accepts a family name. For project edits, use the component and material IDs from the customer's Project. Read the physical target assessment separately from the conditional assessment; the execution exit status describes whether the run completed. Select a manufacturer's average only for its original band and matching component, with `--manufacturer-average`. Read the applicability and comparison status: partial coverage, a component average and an estimated value answer different questions.

Report the option ID and source, original relation (including strictness), monitor and units, skipped baseline, conditional value or endpoints, change and target assessment before/after. Keep a conditional estimate labeled even when it crosses a target. If the output gives only a component statistic or no comparable monitor value, explain why a system-level delta or pass/fail cannot be given. Skipping restores the existing loss model. Each selected option is compared independently with the physical baseline.

Keep the conditional budget separate from the physical ledger. An upper limit on bulk extinction implies a lower limit on direct internal transmission for the matched path. Extinction includes possible scattering. Computing heat needs incident power and absorption evidence. Finished-window transmission includes its surfaces; applying those surface losses again would double count them. Record unmodeled channels or optional assumptions explicitly.
