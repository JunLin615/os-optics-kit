# Manufacturing parameters

Project `5000548a.json` (SHA-256 `81094ef6ff8319ad0d6743b59fd3cfe780e87b2bdfbee97cf76805d5fae30843`), configuration none. Surface table `opensci.surface_table` version 1, 8 surfaces. Lengths in mm.

| Element | Material | n_d | V_d | CT | ET | Outline Ø | R front | R back | Missing |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| L1 | LAC7 | 1.6515987832 | 58.40390691 | 1.106 | 1.699703 | 7.597245371742 | 15.387000000000000150869535 CX | 7.27799999999999888850384 CC | 4 |
| L2 | CAF2 | 1.4338492788 | 94.99585441 | 2.902 | 0.767335 | 8.043617104422 | 7.59600000000000041778 CX | 8.7219999999999992089146 CX | 11 |
| L3 | LAC7 | 1.6515987832 | 58.40390691 | 1.091 | 2.011069 | 8.168534358102 | 407.06000000000000418539092 CX | 9.33799999999999964590304 CC | 12 |
| L4 | CAF2 | 1.4338492788 | 94.99585441 | 3.025 | 1.246565 | 8.606920255594 | 8.87600000000000012568416 CX | 14.249000000000001743350901 CX | 13 |

## L1

Part `P-E681D9B5F9`, component `L1`, table surfaces 0, 1. Glass `HOYA_LAC7` (LAC7; catalog HOYA_LAC7, release 2026-01-01.2, edition 2017-04-01).

| Field | Value | Unit | ISO 10110 | Source |
| --- | --- | --- | --- | --- |
| part_number | MS-1001 |  |  | spec:parts.L1.part_number |
| revision | A |  |  | spec:defaults.revision |
| title | Front meniscus |  |  | spec:parts.L1.title |
| material.nd | 1.6515987832 |  |  | surface_table:materials[0].nd |
| material.vd | 58.40390691 |  |  | surface_table:materials[0].vd |
| material.designation | LAC7 (HOYA) |  |  | spec:parts.L1.material.designation |
| material.stress_birefringence | path difference 10 nm/cm |  | 0/ 10 | spec:defaults.material.stress_birefringence |
| material.bubbles | number 2; size 0.1 mm; total area 0.02 mm² |  | 1/ 2×0.1 | spec:defaults.material.bubbles |
| material.inhomogeneity | homogeneity class 1; index variation peak to valley 40 × 1e-6; striae class 1; striae area 30nm 10 % |  | 2/ 1;1 | spec:parts.L1.material.inhomogeneity |
| centre_thickness | 1.106 | mm |  | surface_table:surfaces[0].thickness_mm |
| centre_thickness_tolerance | +0.05/-0.05 | mm | ±0.05 | spec:defaults.centre_thickness_tolerance |
| edge_thickness | 1.699703 | mm |  | lens_part:edge_thickness |
| outline_diameter | 7.597245371742 | mm |  | surface_table:surfaces[0].profile_semi_diameter_mm |
| outline_tolerance | +0/-0.02 | mm | +0/-0.02 | spec:defaults.outline_tolerance |
| centering | tilt 120 arcsec |  | 4/ 2' | spec:defaults.centering |
| surfaces.S1.radius | 15.387000000000000150869535 | mm | 15.387000000000000150869535 CX | surface_table:surfaces[0].radius_mm |
| surfaces.S1.conic | 0 |  |  | surface_table:surfaces[0].conic |
| surfaces.S1.radius_tolerance | +0.1/-0.1 | % | ±0.1% | spec:parts.L1.surfaces.S1.radius_tolerance |
| surfaces.S1.clear_aperture_diameter | 7.45859287301 | mm |  | surface_table:surfaces[0].clear_semi_diameter_mm |
| surfaces.S1.mechanical_diameter | 7.597245371742 | mm |  | surface_table:surfaces[0].mechanical_semi_diameter_mm |
| surfaces.S1.sag_at_clear_aperture | 0.458768 | mm |  | lens_part:surfaces.S1.sag_at_clear_aperture |
| surfaces.S1.sag_at_outline | 0.476258 | mm |  | lens_part:surfaces.S1.sag_at_outline |
| surfaces.S1.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S1.slope_error | missing |  |  |  |
| surfaces.S1.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S1.laser_damage | missing |  |  |  |
| surfaces.S1.roughness | missing |  |  |  |
| surfaces.S1.coating | AR 450-650 nm, Ravg < 0.5% |  |  | spec:parts.L1.surfaces.S1.coating |
| surfaces.S1.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |
| surfaces.S2.radius | 7.27799999999999888850384 | mm | 7.27799999999999888850384 CC | surface_table:surfaces[1].radius_mm |
| surfaces.S2.conic | 0 |  |  | surface_table:surfaces[1].conic |
| surfaces.S2.radius_tolerance | +0.01/-0.01 | mm | ±0.01 | spec:parts.L1.surfaces.S2.radius_tolerance |
| surfaces.S2.clear_aperture_diameter | 7.597245371742 | mm |  | surface_table:surfaces[1].clear_semi_diameter_mm |
| surfaces.S2.mechanical_diameter | 7.597245371742 | mm |  | surface_table:surfaces[1].mechanical_semi_diameter_mm |
| surfaces.S2.sag_at_clear_aperture | 1.069961 | mm |  | lens_part:surfaces.S2.sag_at_clear_aperture |
| surfaces.S2.sag_at_outline | 1.069961 | mm |  | lens_part:surfaces.S2.sag_at_outline |
| surfaces.S2.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S2.slope_error | missing |  |  |  |
| surfaces.S2.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S2.laser_damage | threshold energy density 5 J/cm²; wavelength 532 nm; duration 10 ns |  | 6/ 5 J/cm²; 532 nm; 10 ns | spec:parts.L1.surfaces.S2.laser_damage |
| surfaces.S2.roughness | P3 |  |  | spec:parts.L1.surfaces.S2.roughness |
| surfaces.S2.coating | AR 450-650 nm, Ravg < 0.5% |  |  | spec:parts.L1.surfaces.S2.coating |
| surfaces.S2.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |

## L2

Part `P-6AEE0B3DAF`, component `L2`, table surfaces 2, 3. Glass `INFRARED_CAF2` (CAF2; catalog INFRARED_CAF2, release 2026-01-01.2, edition 2019-01-23).

| Field | Value | Unit | ISO 10110 | Source |
| --- | --- | --- | --- | --- |
| part_number | L2 |  |  | element_id |
| revision | A |  |  | spec:defaults.revision |
| title | missing |  |  |  |
| material.nd | 1.4338492788 |  |  | surface_table:materials[1].nd |
| material.vd | 94.99585441 |  |  | surface_table:materials[1].vd |
| material.designation | missing |  |  |  |
| material.stress_birefringence | path difference 10 nm/cm |  | 0/ 10 | spec:defaults.material.stress_birefringence |
| material.bubbles | number 2; size 0.1 mm; total area 0.02 mm² |  | 1/ 2×0.1 | spec:defaults.material.bubbles |
| material.inhomogeneity | missing |  |  |  |
| centre_thickness | 2.902 | mm |  | surface_table:surfaces[2].thickness_mm |
| centre_thickness_tolerance | +0.02/-0.02 | mm | ±0.02 | requirements:parts.L2.centre_thickness_tolerance_mm |
| edge_thickness | 0.767335 | mm |  | lens_part:edge_thickness |
| outline_diameter | 8.043617104422 | mm |  | surface_table:surfaces[2].profile_semi_diameter_mm |
| outline_tolerance | +0/-0.02 | mm | +0/-0.02 | spec:defaults.outline_tolerance |
| centering | tilt 120 arcsec |  | 4/ 2' | spec:defaults.centering |
| surfaces.S1.radius | 7.59600000000000041778 | mm | 7.59600000000000041778 CX | surface_table:surfaces[2].radius_mm |
| surfaces.S1.conic | 0 |  |  | surface_table:surfaces[2].conic |
| surfaces.S1.radius_tolerance | missing |  |  |  |
| surfaces.S1.clear_aperture_diameter | 7.78435929411 | mm |  | surface_table:surfaces[2].clear_semi_diameter_mm |
| surfaces.S1.mechanical_diameter | 8.043617104422 | mm |  | surface_table:surfaces[2].mechanical_semi_diameter_mm |
| surfaces.S1.sag_at_clear_aperture | 1.072952 | mm |  | lens_part:surfaces.S1.sag_at_clear_aperture |
| surfaces.S1.sag_at_outline | 1.152067 | mm |  | lens_part:surfaces.S1.sag_at_outline |
| surfaces.S1.form | pv=100 nm; rms=20 nm; definition=IRREGULARITY; test_domain=(kind=CLEAR_APERTURE) |  |  | requirements:parts.L2.surfaces.S1.form |
| surfaces.S1.slope_error | slope=1 um/mm; window_mm=1 |  |  | requirements:parts.L2.surfaces.S1.slope_error |
| surfaces.S1.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S1.laser_damage | missing |  |  |  |
| surfaces.S1.roughness | missing |  |  |  |
| surfaces.S1.coating | missing |  |  |  |
| surfaces.S1.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |
| surfaces.S2.radius | -8.7219999999999992089146 | mm | 8.7219999999999992089146 CX | surface_table:surfaces[3].radius_mm |
| surfaces.S2.conic | 0 |  |  | surface_table:surfaces[3].conic |
| surfaces.S2.radius_tolerance | +0.2/-0.2 | % | ±0.2% | requirements:parts.L2.surfaces.S2.radius_tolerance |
| surfaces.S2.clear_aperture_diameter | 8.043617104422 | mm |  | surface_table:surfaces[3].clear_semi_diameter_mm |
| surfaces.S2.mechanical_diameter | 8.043617104422 | mm |  | surface_table:surfaces[3].mechanical_semi_diameter_mm |
| surfaces.S2.sag_at_clear_aperture | -0.982598 | mm |  | lens_part:surfaces.S2.sag_at_clear_aperture |
| surfaces.S2.sag_at_outline | -0.982598 | mm |  | lens_part:surfaces.S2.sag_at_outline |
| surfaces.S2.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S2.slope_error | missing |  |  |  |
| surfaces.S2.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S2.laser_damage | missing |  |  |  |
| surfaces.S2.roughness | missing |  |  |  |
| surfaces.S2.coating | missing |  |  |  |
| surfaces.S2.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |

## L3

Part `P-39B2483B02`, component `L3`, table surfaces 4, 5. Glass `HOYA_LAC7` (LAC7; catalog HOYA_LAC7, release 2026-01-01.2, edition 2017-04-01).

| Field | Value | Unit | ISO 10110 | Source |
| --- | --- | --- | --- | --- |
| part_number | MS-1003 |  |  | spec:parts.L3.part_number |
| revision | A |  |  | spec:defaults.revision |
| title | missing |  |  |  |
| material.nd | 1.6515987832 |  |  | surface_table:materials[0].nd |
| material.vd | 58.40390691 |  |  | surface_table:materials[0].vd |
| material.designation | missing |  |  |  |
| material.stress_birefringence | path difference 10 nm/cm |  | 0/ 10 | spec:defaults.material.stress_birefringence |
| material.bubbles | number 2; size 0.1 mm; total area 0.02 mm² |  | 1/ 2×0.1 | spec:defaults.material.bubbles |
| material.inhomogeneity | missing |  |  |  |
| centre_thickness | 1.091 | mm |  | surface_table:surfaces[4].thickness_mm |
| centre_thickness_tolerance | +0.05/-0.05 | mm | ±0.05 | spec:defaults.centre_thickness_tolerance |
| edge_thickness | 2.011069 | mm |  | lens_part:edge_thickness |
| outline_diameter | 8.168534358102 | mm |  | surface_table:surfaces[4].profile_semi_diameter_mm |
| outline_tolerance | +0/-0.02 | mm | +0/-0.02 | spec:defaults.outline_tolerance |
| centering | tilt 120 arcsec |  | 4/ 2' | spec:defaults.centering |
| surfaces.S1.radius | 407.06000000000000418539092 | mm | 407.06000000000000418539092 CX | surface_table:surfaces[4].radius_mm |
| surfaces.S1.conic | 0 |  |  | surface_table:surfaces[4].conic |
| surfaces.S1.radius_tolerance | +0.5/-0.5 | mm | ±0.5 | spec:parts.L3.surfaces.S1.radius_tolerance |
| surfaces.S1.clear_aperture_diameter | 8.055301879316 | mm |  | surface_table:surfaces[4].clear_semi_diameter_mm |
| surfaces.S1.mechanical_diameter | 8.168534358102 | mm |  | surface_table:surfaces[4].mechanical_semi_diameter_mm |
| surfaces.S1.sag_at_clear_aperture | 0.019926 | mm |  | lens_part:surfaces.S1.sag_at_clear_aperture |
| surfaces.S1.sag_at_outline | 0.020490 | mm |  | lens_part:surfaces.S1.sag_at_outline |
| surfaces.S1.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S1.slope_error | missing |  |  |  |
| surfaces.S1.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S1.laser_damage | missing |  |  |  |
| surfaces.S1.roughness | missing |  |  |  |
| surfaces.S1.coating | missing |  |  |  |
| surfaces.S1.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |
| surfaces.S2.radius | 9.33799999999999964590304 | mm | 9.33799999999999964590304 CC | surface_table:surfaces[5].radius_mm |
| surfaces.S2.conic | 0 |  |  | surface_table:surfaces[5].conic |
| surfaces.S2.radius_tolerance | missing |  |  |  |
| surfaces.S2.clear_aperture_diameter | 8.168534358102 | mm |  | surface_table:surfaces[5].clear_semi_diameter_mm |
| surfaces.S2.mechanical_diameter | 8.168534358102 | mm |  | surface_table:surfaces[5].mechanical_semi_diameter_mm |
| surfaces.S2.sag_at_clear_aperture | 0.940560 | mm |  | lens_part:surfaces.S2.sag_at_clear_aperture |
| surfaces.S2.sag_at_outline | 0.940560 | mm |  | lens_part:surfaces.S2.sag_at_outline |
| surfaces.S2.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S2.slope_error | missing |  |  |  |
| surfaces.S2.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S2.laser_damage | missing |  |  |  |
| surfaces.S2.roughness | missing |  |  |  |
| surfaces.S2.coating | missing |  |  |  |
| surfaces.S2.chamfer | none | mm | none | spec:parts.L3.surfaces.S2.chamfer |

## L4

Part `P-51C85F1631`, component `L4`, table surfaces 6, 7. Glass `INFRARED_CAF2` (CAF2; catalog INFRARED_CAF2, release 2026-01-01.2, edition 2019-01-23).

| Field | Value | Unit | ISO 10110 | Source |
| --- | --- | --- | --- | --- |
| part_number | L4 |  |  | element_id |
| revision | A |  |  | spec:defaults.revision |
| title | missing |  |  |  |
| material.nd | 1.4338492788 |  |  | surface_table:materials[1].nd |
| material.vd | 94.99585441 |  |  | surface_table:materials[1].vd |
| material.designation | missing |  |  |  |
| material.stress_birefringence | path difference 10 nm/cm |  | 0/ 10 | spec:defaults.material.stress_birefringence |
| material.bubbles | number 2; size 0.1 mm; total area 0.02 mm² |  | 1/ 2×0.1 | spec:defaults.material.bubbles |
| material.inhomogeneity | missing |  |  |  |
| centre_thickness | 3.025 | mm |  | surface_table:surfaces[6].thickness_mm |
| centre_thickness_tolerance | +0.05/-0.05 | mm | ±0.05 | spec:defaults.centre_thickness_tolerance |
| edge_thickness | 1.246565 | mm |  | lens_part:edge_thickness |
| outline_diameter | 8.606920255594 | mm |  | surface_table:surfaces[6].profile_semi_diameter_mm |
| outline_tolerance | +0/-0.02 | mm | +0/-0.02 | spec:defaults.outline_tolerance |
| centering | tilt 120 arcsec |  | 4/ 2' | spec:defaults.centering |
| surfaces.S1.radius | 8.87600000000000012568416 | mm | 8.87600000000000012568416 CX | surface_table:surfaces[6].radius_mm |
| surfaces.S1.conic | 0 |  |  | surface_table:surfaces[6].conic |
| surfaces.S1.radius_tolerance | missing |  |  |  |
| surfaces.S1.clear_aperture_diameter | 8.352568850944 | mm |  | surface_table:surfaces[6].clear_semi_diameter_mm |
| surfaces.S1.mechanical_diameter | 8.606920255594 | mm |  | surface_table:surfaces[6].mechanical_semi_diameter_mm |
| surfaces.S1.sag_at_clear_aperture | 1.043885 | mm |  | lens_part:surfaces.S1.sag_at_clear_aperture |
| surfaces.S1.sag_at_outline | 1.113036 | mm |  | lens_part:surfaces.S1.sag_at_outline |
| surfaces.S1.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S1.slope_error | missing |  |  |  |
| surfaces.S1.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S1.laser_damage | missing |  |  |  |
| surfaces.S1.roughness | missing |  |  |  |
| surfaces.S1.coating | missing |  |  |  |
| surfaces.S1.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |
| surfaces.S2.radius | -14.249000000000001743350901 | mm | 14.249000000000001743350901 CX | surface_table:surfaces[7].radius_mm |
| surfaces.S2.conic | 0 |  |  | surface_table:surfaces[7].conic |
| surfaces.S2.radius_tolerance | missing |  |  |  |
| surfaces.S2.clear_aperture_diameter | 8.606920255594 | mm |  | surface_table:surfaces[7].clear_semi_diameter_mm |
| surfaces.S2.mechanical_diameter | 8.606920255594 | mm |  | surface_table:surfaces[7].mechanical_semi_diameter_mm |
| surfaces.S2.sag_at_clear_aperture | -0.665398 | mm |  | lens_part:surfaces.S2.sag_at_clear_aperture |
| surfaces.S2.sag_at_outline | -0.665398 | mm |  | lens_part:surfaces.S2.sag_at_outline |
| surfaces.S2.form | power 546.07 nm; irregularity 136.5175 nm (fringe spacings of λ = 546.07 nm / 2, λ not stated) |  | 3/ 2(0.5) | spec:defaults.surfaces.*.form |
| surfaces.S2.slope_error | missing |  |  |  |
| surfaces.S2.imperfections | number 2; size 0.1 mm; total area 0.02 mm² |  | 5/ 2×0.1 | spec:defaults.surfaces.*.imperfections |
| surfaces.S2.laser_damage | missing |  |  |  |
| surfaces.S2.roughness | missing |  |  |  |
| surfaces.S2.coating | missing |  |  |  |
| surfaces.S2.chamfer | width=0.2; angle_deg=45; width_tolerance=+0.1/-0.1 | mm | 0.2 ±0.1 × 45° | spec:defaults.surfaces.*.chamfer |

## Missing fields

- L1: surfaces.S1.slope_error, surfaces.S1.laser_damage, surfaces.S1.roughness, surfaces.S2.slope_error
- L2: title, material.designation, material.inhomogeneity, surfaces.S1.radius_tolerance, surfaces.S1.laser_damage, surfaces.S1.roughness, surfaces.S1.coating, surfaces.S2.slope_error, surfaces.S2.laser_damage, surfaces.S2.roughness, surfaces.S2.coating
- L3: title, material.designation, material.inhomogeneity, surfaces.S1.slope_error, surfaces.S1.laser_damage, surfaces.S1.roughness, surfaces.S1.coating, surfaces.S2.radius_tolerance, surfaces.S2.slope_error, surfaces.S2.laser_damage, surfaces.S2.roughness, surfaces.S2.coating
- L4: title, material.designation, material.inhomogeneity, surfaces.S1.radius_tolerance, surfaces.S1.slope_error, surfaces.S1.laser_damage, surfaces.S1.roughness, surfaces.S1.coating, surfaces.S2.radius_tolerance, surfaces.S2.slope_error, surfaces.S2.laser_damage, surfaces.S2.roughness, surfaces.S2.coating

## Limitations

- Elements are keyed by the Project's component instance id (L2:G1 for a glass gap of a cemented component): an edit that renumbers the components renames the rows. part_id identifies the nominal part itself (glass, thickness, outline, surfaces, coatings): it survives renumbering, changes with the part, and equal parts share it.
- Mirrors are not in the table: the Engine's surface table holds transmitting surfaces on one axis only, so a system with a mirror is refused.
- An ISO 10110 text is converted to fixed units as far as it is read; this states no conformity with the standard.
- Edge thickness and sags are computed by the kit from the nominal model and written to 1e-6 mm; every other number is the surface table's or an input file's exact decimal text.
- Sags are measured from the surface vertex along +Z (the direction light travels); a surface whose mechanical edge lies inside the part outline is held flat beyond it.
- n_d is written only where the glass's declared validity band (vacuum wavelengths) holds the d line, and V_d only where it holds the d, F and C lines; a value the surface table extrapolates beyond the band is not written. A constant-index glass has no V_d.
- The PDF (--pdf) is the Markdown file typeset in one monospaced font (export_pdf); a character the font does not hold is printed as ? and listed in the loss log (PDF_CHARACTER_REPLACED).
- No tolerance study was given (--tolerance): the simulated tolerances of the elements are not stated.
