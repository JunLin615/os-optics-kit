# A condenser that meets its target and is hard to make

English · [简体中文](README.zh-CN.md)

Two lenses focus a 633 nm laser beam with a 2.5 mm waist radius to an RMS spot of 9 µm. The optical target is met, so
the run says nothing about the glass. The glass is the problem: this design has deliberate defects for
`os-optics-kit dfx check` to find.

- **L1**, biconvex N-BK7, 20 mm diameter, 8.1 mm thick, radii ±15 mm. It comes to an almost sharp edge, and its clear
  aperture of 19.4 mm runs almost to the rim.
- **L2**, an F2 meniscus of the same diameter, only 1.2 mm thick at its centre, sits 0.1 mm behind L1.
- The anti-reflection coating is stated for 0° to 15°. The barrel holds the lenses with retaining rings of 19 mm bore.

![3D view: the laser source, the thick biconvex lens, the thin meniscus behind it and the focal plane](images/iso.png)

![Section through the axis: the sharp edge of L1, the thin L2 and the rays to the focus](images/section.png)

## Run it

```bash
os-optics-kit cases copy dfx-review --dest .
cd dfx-review
os-optics project run project.json --out-dir run
os-optics results targets run
```

| Target | Value | Bound | Assessment |
| --- | --- | --- | --- |
| `spot_rms` | 0.00892 mm | ≤ 0.02 mm | MET |

Verified with os-optics 0.19.0. The run status is OUT_OF_MODEL_SCOPE, because the Gaussian beam model does not describe
this aberrated focus. The target reads the traced pupil rays.

## Check the manufacture

The check is a separate step that you run yourself. No run and no `cases verify` calls it.

```bash
os-optics-kit dfx check run --requirements data/requirements.json --out dfx
```

It takes the saved run, because the angles of incidence come from its rays, and `data/requirements.json`, which states
the opening of the retaining rings. DFM is WARNING, with these ten advisory rows in `dfx/dfx.md`:

| Rule | Subject | Measured | Limit | What it means |
| --- | --- | --- | --- | --- |
| `FAB.ET.BLANK.MIN` | L1 | -0.476 mm | ≥ 0.7 mm | the blank, 1 mm larger before edging, has no edge left |
| `FAB.ASPECT.MAX` | L2 | 16.7 | ≤ 10 | diameter over thickness: the lens bends while it is polished |
| `FAB.CA.MARGIN.MIN` | L1/S1 | 0.3 mm | ≥ 1.0 mm | too little glass outside the clear aperture |
| `FAB.CA.MARGIN.MIN` | L1/S2 | 0.3 mm | ≥ 1.0 mm | the same on the back |
| `FAB.CA.RATIO.MAX` | L1/S1 | 0.97 | ≤ 0.90 | clear over physical diameter |
| `FAB.CA.RATIO.MAX` | L1/S2 | 0.97 | ≤ 0.90 | the same on the back |
| `FAB.CA.MOUNT.MIN` | L1/S1 | -0.2 mm | ≥ 0 mm | the ring covers the outer 0.2 mm of the clear aperture |
| `FAB.CA.MOUNT.MIN` | L1/S2 | -0.2 mm | ≥ 0 mm | the same on the back |
| `FAB.AOI.RANGE` | L1/S2 | 5.22° | ≤ 0° | rays reach 20.2°, the coating is stated to 15° |
| `FAB.AOI.RANGE` | L2/S1 | 4.78° | ≤ 0° | rays reach 19.8° |

These are published typical capabilities and stated assumptions, not a supplier's answer. The angles hold for the
recorded rays, which reach 2.9 mm of the 9.7 mm clear radius. A larger beam would meet the coating at steeper angles.
The assembly rows that need an assembly plan are `NOT_EVALUATED`, and DFA is therefore UNKNOWN.

## A spacer that is too short

`data/short-spacer.json` is the same design with L2 0.2 mm closer, as a spacer made too short would leave it. The two
lenses then overlap by 0.1 mm on the axis.

```bash
os-optics-kit dfx check data/short-spacer.json --family dfa --out dfx-spacer
```

| Rule | Subject | Measured | Limit | Outcome |
| --- | --- | --- | --- | --- |
| `DFA.OVERLAP` | L1+L2 | 1 | ≤ 0 | FAIL |

`os-optics project run` refuses this Project with the same finding (`OPTICAL_BODIES_OVERLAP`).

The limits, their sources and the other rules are described in the
[DFX guide](https://github.com/JunLin615/os-optics-kit/blob/main/docs/en/dfx.md).
