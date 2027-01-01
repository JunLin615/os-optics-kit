# lens-starting-point: worked example

Recorded with os-optics-lens `main` 684c423d (bundled snapshot `4f58a3f9a3974a53`, 2880 records), os-optics
`main` 03472429 and os-optics-kit `main`. `python scripts/lens_workflow_smoke.py NEW_DIR` (kit checkout) reruns
every step.
It fails on a failed command or a moved fact of the fixed revisions: chosen record unlisted, its revision,
SHA-256, step 7-8 results; the reference's revision, publication, members, facts. Collection facts (snapshot,
totals, rank, outcome, listed and compared rows) go only to `drift`.

Brief: a 35 mm f/2 full-frame mirrorless prime, visible. Hard: focal length 33-37 mm, entrance-pupil f-number
<= 2.0, F, d, C lines sampled, image circle >= 43.27 mm. Target: 35 mm, tolerance 2 mm. Preference: long back
focus (>= 16 mm, last powered vertex to sensor).

1. `os-optics-lens fields --filter design_type=camera_lens --fact image_format.image_circle_diameter_mm`:
   `records: 22`, so the image circle is checked after retrieval.
2. Specification search:

   ```
   os-optics-lens search --mode specification --filter design_type=camera_lens --filter image_format=full_frame \
     --where 'first_order.effective_focal_length_mm between_inclusive [33,37]' \
     --where 'aperture.entrance_pupil_f_number lte 2.0' --where 'image_format.image_circle_diameter_mm gte 43.27'
   ```

   `evaluated 947, MATCH 0, UNCONFIRMED 29, DOES_NOT_MATCH 918`: no record states every fact.
3. `os-optics-lens search --request brief-start.json` (request: `workflows/lens-starting-point/brief.md`):
   MATCH 5, UNCONFIRMED 3, 939 fail a hard limit. 1 `lens-42d6d39d6c43` MATCH, a retrofocus 35.00 mm f/0.96,
   back focus 18.77 mm, track 144.3 mm; 2 `lens-6748f12b47ea` MATCH, f/1.4; 3-5 35-36 mm f/1.8-1.86 MATCH;
   6 `lens-a121a83626ae` UNCONFIRMED, a zoom at 35 mm f/1.95 (`fdc` `FACT_MISSING`).
4. `os-optics-lens compare lens-42d6d39d6c43 lens-a121a83626ae lens-6748f12b47ea lens-fe4a8c8dea8c
   --fields ...`: focal length, back focus `comparable: false` (wavelength, cover glass); f-number
   `[0.96, 1.95, 1.4, 1.85]`, comparable; the zoom lacks back focus, track, wavelengths; the f/1.4's 37.27 mm back focus
   suits an SLR.
5. Chosen `lens-42d6d39d6c43`, revision 2: configuration `null`, members L01-L13 with stops `STOP` and
   `MOUNT`, no evidence. `--provenance`: `self_built`, `OpenSci`. Notices `LICENSE` (`licenses/attributions.json`),
   `License-Expression` MIT.
6. `os-optics-lens project lens-42d6d39d6c43 --out lens-42d6d39d6c43.project.json`: `written_sha256`
   `c25ee520...b595d` = `native_project.sha256` = the file's SHA-256.
7. `os-optics project check`: `ACCEPTED`. `os-optics project paraxial ... --components Objective --wavelength-nm
   587.7218659920181`: `efl_mm` 35.0027. `os-optics project evaluate`: `COMPLETED`, `requirements.declared`
   false. `os-optics-kit field-points lens-42d6d39d6c43.project.json --plane Sensor --out field-points
   --angles-deg 0,10`: refused, `STOP_AMBIGUOUS`.
8. Hand-off `work.json` + `work.source.json`; `os-optics-kit edit work.json --describe` lists `Objective`,
   `AxialSource`, `Sensor`. Added target `focus_d` (`waist_distance_x_mm` at `Sensor`, `AxialSource`,
   587.72 nm, 0 +/- 0.05 mm), ran with `edit --run`: `MET`, -0.0087 mm (the axial evaluation beam's waist,
   not the full aperture's best focus).

Not run-assessed: f-number, back focus (record facts; cover glass included), image circle (unknown). Departures:
f/0.96 is far faster than needed; a 144 mm track. Reference layout `lens-713cf6863c44`:
`workflows/lens-starting-point/reference-layout.md`.
