---
name: barrel
description: Put a provisional opaque barrel (straight or stepped, lips, baffles) around a coaxial lens or lens group as a derived Project, and measure per field and wavelength which light it takes.
version: 0.1.0
command: os-optics-kit barrel
requires: os-optics>=0.19,<0.20
kind: tool
---

# barrel

## When to use

- Offer it when a lens goes into a tight space, a tube size is given, or the light at the edge of the field matters: "I
  can put a provisional barrel around it and show what it cuts." Run it when the user agrees or asks (镜筒).
- To see which light runs past a lens, between lenses, and would be stopped by a housing.

## When not to use

- As a step of every lens design: a lens without a barrel is complete.
- A real mount exists as CAD: `cad import --into` (`tools/cad.md`). A tube to manufacture: this is not a mechanical design.

## Inputs

- `barrel generate P.json --lens L1 --lens L2 --out housed.json [--report barrel.json]`: every lens and stop inside, or a
  compound unit's id. Several configurations: `--configuration ID`.
- `--style stepped`: a bore per lens. `--bore-radius MM` or `L2=MM`; else glass + `--clearance` (0.1). `--wall` (2),
  `--front-extension`, `--back-extension` (2).
- `--front-lip R[,T]`, `--back-lip R[,T]`, `--baffle Z,R[,T]`: mm; Z from the first `--lens`'s origin, along its +Z.
- `barrel compare housed.json --out compare.json [--project P.json] [--monitor ID] [--source ID] [--rays 96]`.
  Without a `system_aperture`, a thin probe beam tests only its own path: `--beam-diameter MM` fills the opening.
- `barrel check housed.json [--project P.json]`: is the barrel still the one for these lenses?

## Outputs

- `GENERATED`: the derived Project; P.json is unchanged. Tell the user the assumed clearance, wall and extensions, and
  `warnings`. Generating again replaces the barrel.
- `COMPARED`: per source and wavelength `bare_fraction`, `housed_fraction`, `lost_fraction` of the same launched rays, and
  `blocked_by` (part, wall, place). `classes` separates rays newly blocked, rays that ran past a lens, and rays lost
  already. `INCOMPLETE` (exit 2): a field has a `code` and no numbers; say so.
- Exit 4, nothing written: `BORE_INSIDE_GLASS` (with the radius needed), `LAYOUT_NOT_COAXIAL`, `LAYOUT_UNSUPPORTED`,
  `RING_MEETS_ELEMENT`, `PROJECT_REJECTED` (another part in the way), `BARREL_STALE` (generate again).

## Minimal example

```sh
os-optics-kit barrel generate lens.json --lens L1 --lens L2 --out housed.json --report barrel.json
os-optics-kit barrel compare housed.json --project lens.json --out compare.json
```

## Limits

- Walls absorb everything: no scatter, reflections or ghosts.
- Quote losses from `barrel compare`, not from a run of the housed Project: the Engine does not reduce a beam's power
  where a facet cuts only its edge.
- Relative illumination and MTF at sensor points: `os-optics project sensor-imaging`, one request for both Projects.
- Extended emitters are not compared, nor diverging beams without a `system_aperture`.
- No lip or baffle inside a compound unit.

## Version

0.1.0 adds the tool.
