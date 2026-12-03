# lens-starting-point: worked example

Recorded with os-optics-lens built from `main` 8c911d8e (bundled index, snapshot `d641fe50020a2391`, 2804
records), os-optics 0.15.0 and os-optics-kit 0.6.0. Results change as the collection grows: in a kit checkout,
`python scripts/lens_workflow_smoke.py NEW_DIR` reruns every step and names any fact that moved.

Brief: a 35 mm f/2 full-frame mirrorless prime, visible. Hard: focal length 33-37 mm, entrance-pupil f-number
<= 2.0, F, d, C lines sampled, image circle >= 43.27 mm. Target: 35 mm, tolerance 2 mm. Preference: long back
focus (last powered vertex to sensor, >= 16 mm).

1. `os-optics-lens fields --filter design_type=camera_lens --fact image_format.image_circle_diameter_mm`:
   `records: 2`. The image circle becomes a check after retrieval.
2. Specification search:

   ```
   os-optics-lens search --mode specification --filter design_type=camera_lens --filter image_format=full_frame \
     --where 'first_order.effective_focal_length_mm between_inclusive [33,37]' \
     --where 'aperture.entrance_pupil_f_number lte 2.0' --where 'image_format.image_circle_diameter_mm gte 43.27'
   ```

   `evaluated 944, MATCH 0, UNCONFIRMED 33, DOES_NOT_MATCH 911`: no record states every fact.
3. `os-optics-lens search --request brief-start.json` (the request in `workflows/lens-starting-point/brief.md`):
   1 `retrofocus-35-f1` MATCH, 35.00 mm, f/0.96, back focus 18.77 mm, track 144.3 mm;
   2 `pancake-28-f2-trial` MATCH, 28.03 mm (3.5 tolerances off), f/1.99, track 35.4 mm.
4. `os-optics-lens compare retrofocus-35-f1 pancake-28-f2-trial patent-us4018512-ex01
   nikon-fx-nikon-35mm-f1p85-if-nikkor-z-35mm-f1p8-s --fields ...`: the focal-length, f-number and back-focus
   rows are `comparable: false` (wavelength 587.72 or 587.56 nm, cover glass in or out); the Nikon record has no
   f-number (`missing: [3]`); `patent-us4018512-ex01` has a 37.5 mm back focus (an SLR layout).
5. Chosen `retrofocus-35-f1`, revision 1: one configuration (`null`), lens members L01-L13 with `STOP` and a
   `MOUNT` stop, no evidence. `--provenance`: an OpenSci design study re-optimized from US20250258361A1
   example 3, MIT.
6. `os-optics-lens project retrofocus-35-f1 --out retrofocus-35-f1.project.json`: `written_sha256`
   `f8aac829...4150c`, equal to `native_project.sha256` and to the file's SHA-256.
7. `os-optics project check`: `ACCEPTED`, `catalog_version` null. `os-optics project paraxial ... --components
   Objective --wavelength-nm 587.7218659920181`: `efl_mm` 35.0027. `os-optics project evaluate`: `COMPLETED`,
   `requirements.declared` false: the record assesses no requirement.
8. Hand-off: `work.json`, `work.source.json`; `os-optics-kit edit work.json --describe` lists `Objective`,
   `AxialSource`, `Sensor`. Added target `focus_d` (`waist_distance_x_mm` at `Sensor`, `AxialSource`,
   587.72 nm, 0 +/- 0.05 mm) and ran it with `edit --run`: `MET`, -0.0087 mm. It reads the axial evaluation
   beam's waist (0.75 mm radius), not the best focus of the full aperture.

Not assessed by a run: f-number (record fact 0.96), back focus (record fact, cover glass included), image circle
(unknown: `os-optics-kit field-points` refused this Project, `STOP_AMBIGUOUS`, two stops). Departures: f/0.96 is
far faster than needed, the 144 mm track is long. Reference layout: `patent-us20250258361a1-ex03`, filled in
`workflows/lens-starting-point/reference-layout.md`.
