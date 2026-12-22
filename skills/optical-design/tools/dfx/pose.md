# Check one focus position

`dfx pose` takes a Project before its focus move. It translates every `moving` component by the signed
`--focus-mm` command along design +Z and checks this geometry. The input files are read-only.

```sh
os-optics-kit dfx pose docs/examples/dfx/project.json --identity
os-optics-kit dfx pose docs/examples/dfx/project.json --assembly docs/examples/dfx/assembly.json --focus-mm -0.1 --profile public-screening
```

## Assembly input

Copy the Engine `project_hash` from `--identity` when the fixture is designed. Changing the Project requires
reviewing the fixture and its binding. All distances use mm and all IDs name top-level components.

```json
{
  "project_hash": "<hash from --identity>",
  "moving": ["A"],
  "travel_mm": [-0.2, 0.3],
  "pairs": [["A", "B"]],
  "seats": {
    "A": {"z_mm": 2, "width_mm": 0.4, "inner_radius_mm": 10.1, "outer_radius_mm": 10.4,
          "bond_width_mm": 0.2, "front_allowance_mm": 0.8}
  },
  "hood": {"parts": ["A"], "bore_radius_mm": 11, "opening_radius_mm": 7, "lip_z_mm": -1, "slope": 0.1}
}
```

- Supply at least one of `pairs`, `seats`, `hood`, `rims`. Each pair is ordered along design +Z. Include
  a cover glass as a second lens. The optional `gap_allowance_mm` applies to each pair.
- The seat follows its component's command. Its centred adhesive band stays inside the metal width.
  Optional `front_allowance_mm`, `back_allowance_mm`, `radial_allowance_mm` apply to its margins.
- The front hood is fixed unless `moving: true`. Its lip's rear face starts at `lip_z_mm` at the opening
  and advances by `slope` per radial mm. Optional `axial_allowance_mm` and `radial_allowance_mm` apply.
- `rims` maps each component to surface IDs, each to Engine RimSpec parameters. For example
  `{"A":{"S1":{"outer_radius_mm":10.2,"shoulder_radius_mm":0.05},"S2":{"outer_radius_mm":10.2,"bevel_width_mm":0.02}}}`.
  Expanding the radius requires both faces. A missing Engine rim query yields UNKNOWN.

## Read stdout

- `outcome` and `checks` cover the actual pose. Nonpositive attained clearance fails. An undecided sign
  stays UNKNOWN. Engine errors are retained even when a finite profile gives positive thickness.
- `full_limits` covers the named clearances over the closed travel interval with the stated nonnegative
  adverse allowances. It has its own outcome. It cannot certify unlisted hardware or optical throughput.
- For a round singlet the wall and common-axis air gap use continuous radial bounds. Read `lower_mm`,
  `value_mm`, `r_mm`, `faces`, `tight` and `exhausted`. Off-axis bounds can lack an attained point.
- For several pairs, compare `minimum_air_gap.pair` (attained value) with `bound_pair` (least lower bound).
- `--profile` or `--overlay` adds `manufacture` with profile rules for minimum and edge thickness. Keep the
  coverage of disabled rules. See `tools/dfx/profile.md`.
