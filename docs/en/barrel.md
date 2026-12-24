# Lens barrels

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/barrel.md)

A lens designed as glass alone can pass light that a real housing would stop: rays that miss the next lens, or that cross
the space between two lenses at a steep angle. `os-optics-kit barrel` puts a provisional tube around a coaxial lens or
lens group and measures what it takes. It is an optional step. Nothing else in the Kit generates a barrel or needs one.

The barrel is an opaque, perfectly absorbing part of the traced scene. It is not a mechanical design: it has no threads,
seats, tolerances or mounting stress.

```sh
os-optics-kit barrel generate lens.json --lens L1 --lens STOP --lens L2 --out housed.json --report barrel.json
os-optics-kit barrel compare housed.json --project lens.json --out compare.json
os-optics-kit barrel check housed.json --project lens.json
```

## Generate

`generate` writes a **derived Project**: a copy of the source Project with the barrel as one more part. The source file is
not changed, and the glass, the stop, the light sources and the planes are the same in the copy. For a Project with several
configurations, name one with `--configuration`; the copy holds that configuration only.

Name every lens, stop or compound unit that goes inside with `--lens`. The first one sets the axis: lengths along the
barrel are measured from its origin, along its local +Z.

| Option | Meaning | Default |
| --- | --- | --- |
| `--style straight` or `stepped` | one bore, or a bore per lens with the steps in the middle of the gaps | `straight` |
| `--bore-radius MM`, `ID=MM` | the bore you want, for all or (stepped) for one lens | glass radius + clearance |
| `--clearance MM` | radial gap between glass and bore, where you state no bore | 0.1 |
| `--wall MM` | thinnest wall | 2 |
| `--front-extension`, `--back-extension` | length before the first and behind the last lens | 2 |
| `--front-lip R[,T]`, `--back-lip R[,T]` | a ring of inner radius `R`, `T` thick, at an end | none, `T` = 1 |
| `--baffle Z,R[,T]` | a ring from `Z` on, in a gap between lenses; repeatable | none, `T` = 1 |
| `--facet-error MM` | how far the flat facets may stand outside the round walls | 0.02 |
| `--name ID` | the barrel's part id | `BARREL` |

The size comes from the outer dimensions of the glass (or of a stop's plate), never from the clear apertures. The report
lists both radii for each element, the dimensions, the values you did not state (`assumptions`), and warnings: an element
whose outer radius is only its clear radius, another lens inside the tube that you did not name, an existing housing, a
light source inside the barrel, a step no lens could be put past.

A bore that does not take the glass is refused with the radius it needs (`BORE_INSIDE_GLASS`). It is never enlarged for you,
and the glass is never cut. Decentred or tilted elements (`LAYOUT_NOT_COAXIAL`), mirrors and prisms (`LAYOUT_UNSUPPORTED`)
and rings that would stand in a lens (`RING_MEETS_ELEMENT`) are refused too, and the Engine checks the finished Project for
overlapping parts. When anything is refused, nothing is written.

Generating again, from the source or from the housed Project, replaces the earlier barrel around those lenses.

### Compound units

A compound unit is housed as a whole, by its id. The barrel stands outside the unit's declared envelope, because the Engine
keeps that space free of other parts. Rays that leave the unit sideways between two members do meet the barrel. A lip or a
baffle between members of one unit is not possible.

### Facets

The Engine traces the barrel as flat facets. Each round wall is a regular polygon *around* the stated circle: no part of it
stands inside the stated radius, and it stands outside by at most `geometry.wall_excess_mm`. A smaller `--facet-error` needs
more facets; when the Engine does not take that many, the command says which value works.

## Compare

`compare` launches one set of rays per light source and traces it twice, without and with the barrel. The report is written
only when both traces started from the same origins, in the same directions, with the same weights.

- With a declared `system_aperture`, rays of equal area fill the entrance pupil, which is resolved without the barrel.
- Without one, a collimated Gaussian beam is sampled by rays of equal power over its 1/e² profile. A thin probe beam tests
  only its own path.
- `--beam-diameter MM` instead fills a parallel beam of that diameter along each source's axis. Use it to test the lens's full
  opening when the Project has no `system_aperture`.

Both sides include the losses at the glass (reflection, absorption, clear apertures), so `bare_fraction` can be well below 1.

For each source and wavelength:

| Entry | Meaning |
| --- | --- |
| `monitors` | the observation planes counted: those behind the lenses and the barrel. A plane inside the barrel is used only when no other is left; losses at later walls do not show on it |
| `bare_fraction`, `housed_fraction` | power that reaches an observation plane behind the lenses, as a share of the launched power |
| `lost_fraction` | their difference; `fraction_step` is the share of one ray |
| `lost_share_of_bare` | the loss as a share of what arrived without the barrel |
| `blocked_by` | the walls that stopped rays which arrived before: part, zone (`bore`, `front_lip`, `baffle_1`, `front_face`, ...), rays, fraction, place along the barrel |
| `classes.newly_blocked` | rays that went through every lens and are now stopped |
| `classes.bypassing_blocked`, `bypassing_remaining` | rays that reached the plane past a housed lens, now stopped or still arriving |
| `classes.already_lost`, `already_lost_at` | rays that did not arrive without the barrel either, and where they ended |
| `pupil` | centroid and extent of the arriving rays in the pupil, without and with the barrel |

A loss is given to a part only when the Engine reports that the ray ended there. A field that cannot be compared has the
status `UNAVAILABLE`, a code and a reason, and no numbers; the command then exits with 2 (`INCOMPLETE`). This happens for
an extended emitter, for a diverging beam without a declared `system_aperture` or `--beam-diameter`, and for a source that starts inside the
barrel. By default 96 rays are traced per source and wavelength (`--rays`).

## A barrel that no longer fits

The barrel carries a record of the lenses, the configuration and the prescription it was made for. When the lenses in the
housed Project change, or, with `--project`, those of the source Project or its configuration, `check` answers `STALE` and
`compare` refuses (`BARREL_STALE`). Generate it again. Other changes of the source Project, such as a new light source, are
stated as `source_changed_elsewhere`.

The barrel is part of the saved Project. Reopening the Project, hiding the part in a viewer or changing how a page draws it
does not take it out of the calculation.

## Limits

- Walls absorb every ray. Scatter, wall reflections and ghosts are not modelled.
- Quote the loss from `compare`, not from a run of the housed Project. A run does not reduce a Gaussian beam's power where a
  facet cuts only the beam's edge; the Engine says so in the run's issues.
- `compare` states no relative illumination: its fractions hold for its own launch. `os-optics project sensor-imaging` computes
  relative illumination and MTF at sensor points and takes the barrel's walls as obstacles; give it the same request for the
  source Project and the housed one. It follows light through the lenses only, not past them.
