---
name: design-from-scratch
description: Turn an imaging brief into a self-authored native Project, recover first-order goals and evaluate image quality across fields and wavelengths without a prescription or search. 从零开始设计镜头。
version: 0.1.0
command: os-optics-kit architecture
requires: os-optics>=0.19,<0.20
kind: workflow
---

# design-from-scratch

## When to use

Start directly from a brief, explore a new form or continue after poor matches.
No case, search or donor is needed, regardless of Lens guidance.

## When not to use

Respect a requested starting Project. Import supplied files with `tools/import-prescription.md`.

## Inputs

Separate requirements from assumptions. Fix conjugates, spectral lines, field convention,
aperture, focal length, packaging, focus freedom and the metric and bounds at each condition.
Choose a form that fits the problem. Thin separated groups give a seed power
P ≈ P1 + P2 − gap × P1 × P2 in vacuum. Check real thicknesses and clearances.
Use `tools/materials.md` or inline native records covering all lines. Preserve their source.
Use `tools/architecture.md` for coaxial groups or author other layouts via `guides/project-schema.md`.

## Outputs

Keep the editable trial, inputs, architecture report, trace, and field evidence for each candidate.
Report assumptions, measurements and unmet or unknown requirements separately.

## Minimal example

Brief in an empty directory: propose a first imaging trial for infinity, EFL 45 ± 0.001 mm
at 550 nm, 5 mm entrance pupil. Aim for optical MTF ≥ 0.30 at 20 cycles/mm in both
directions at 0° and 5° at each of 486, 550 and 656 nm on one common plane.

Assume vacuum at 20 °C. Put all power in a spherical singlet to expose colour and
off-axis errors. Start near 1/45 at 0.02/mm. Leave 2 mm behind the front stop
for clearance and oversize the lens for tilted bundles. Assume a synthetic dispersive
glass to test the method. The 2 mm Gaussian waist probes the path. Set the plane near
the target back focus and allow refocusing. Save as `focus.json`.

```json
{"wavelength_nm":550,"waist_radius_mm":2,"image_distance_mm":43.5,
 "groups":[{"opening_diameter_mm":5},
           {"gap_mm":2,"power_per_mm":0.02,"diameter_mm":10,"center_thickness_mm":4,
            "material":{"material_id":"DEMO","basis":"Synthetic example",
                        "sellmeier":{"b":[1,0.2,0.8],"c_um2":[0.006,0.02,100]},"valid_band_nm":[400,700]}}],
 "recovery":{"max_evaluations":25,"efl_mm":{"goal":45,"tolerance":0.001},
             "radii":[{"model_id":"G2","surface_id":"S1","bounds_mm":[20,90]}]}}
```

```sh
os-optics-kit architecture focus.json --out focus
os-optics project check focus/trial/project.json
```

In `focus/architecture.json`, `start.system.efl_mm` was 49.959. Adjusting the front
radius increased power. The final EFL was 45.000 and BFL 43.504 mm. The plane is
near that back focus. On a miss inspect `comparisons`, radius bounds and trace arrivals.
Revise powers, gaps or free surfaces and retry in a new directory.

Continue with `workflows/design-from-scratch/measure.md` for the field test, revision and delivery.

## Limits

RECOVERED checks first order and pupil arrival only. This trial declares no Project targets.

## Version

0.1.0 initial workflow.
