# Physical groups and exact replay

To put two local errors under one 5 µm radial limit, save this spec as `plate.json`.

```json
{
  "design": {"builder": "polarization_control"},
  "samples": 8, "seed": 17, "cohort": "development",
  "parameters": [
    {"name": "dx", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": ["$value", 0, 0]}]},
    {"name": "dy", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": [0, "$value", 0]}]}
  ],
  "physical_groups": [
    {"id": "plate-centering", "kind": "radial", "channels": {"x": ["dx"], "y": ["dy"]},
     "limit": {"value": 5, "unit": "um"}, "distribution": {"kind": "normal", "truncate_sigma": 3}}
  ]
}
```

```sh
os-optics-kit tolerance plate.json --out frozen --draw-only
os-optics-kit tolerance --verify-seed frozen
os-optics-kit tolerance plate.json --replay-samples frozen --plan-only --out replay
```

Declare every parameter in exactly one channel of one group, all members of a group in the same unit.
Keep `ops`, `nominal` and optional `binds` on parameters. Supply the distribution and nonnegative
limit on each group. No capability table supplies a distribution. Without `physical_groups` the existing
independent parameter distributions, draw order and CSV format apply.

Bind a physical field only once. Use one relative transform with scale +1 per rigid axis. Give each
axis of a distinct element its own parameter. Declared bindings must agree with inferable edits.
Only physical groups support `holdout` streams. Keep `targets` and `compute_budget` fixed across samples,
including custom builders. Parameters, active compensators and conditions cannot edit targets or budget.

- `shared` takes `{"value":["nd1","nd2"]}` for one signed error, for example two lenses from one melt.
  A single name gives an independent scalar. Use a separate group for another material property.
- `radial` takes `x` and `y` channels. The limit bounds the vector length. Uniform means uniform area.
  Normal means an isotropic bivariate normal truncated at the limiting radius.
- `surface_pv` takes `quartic`, `astig_0` and `astig_45`. Supply parameters that map the three mode
  amplitudes q, a, b to the same surface. For t = normalized radius squared and angle θ, the height is
  4q t(t−1) + t(a cos 2θ + b sin 2θ)/2. A random mode direction shares one peak-to-valley limit.

Use `{"kind":"uniform"}` or `{"kind":"normal","truncate_sigma":3}` (positive cutoff in σ).
The scalar is centered at zero. Surface PV uses its absolute value. Each group draws by id, seed,
sampler version and cohort (`development` or `holdout`). Changing a limit preserves the standardized
draws but changes the physical errors. Keep the original group ids when comparing designs.

`samples.csv` includes the dimensionless `standard`, group `amplitudes`, signed parameter offsets,
applied values, units and hashes. `sampling.json` records the groups, draw rule, versions and input hash.
`--verify-seed` redraws. `--replay-samples` checks and reuses the archived vectors without drawing.
Use a separate directory and the same seed, cohort, count, units, channels, limits, distributions,
local edits in the same order and zero-tolerance setting. The nominal design can change. Review the resulting physical
mapping and keep the source directory intact.
