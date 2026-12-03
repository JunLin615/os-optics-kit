# lens-starting-point: worked example

Recorded with os-optics-lens `main` 8c911d8e (bundled snapshot `d641fe50020a2391`, 2804 records), os-optics
0.15.0 and os-optics-kit 0.6.0. `python scripts/lens_workflow_smoke.py NEW_DIR` (kit checkout) reruns every step.
It fails on a failed command or a moved fact of the fixed revisions: chosen record unlisted, its revision,
SHA-256, step 7-8 results; the reference's revision, publication, members, facts. Collection facts (snapshot,
totals, rank, outcome, listed and compared rows) go only to `drift`.

Brief: a 35 mm f/2 full-frame mirrorless prime, visible. Hard: focal length 33-37 mm, entrance-pupil f-number
<= 2.0, F, d, C lines sampled, image circle >= 43.27 mm. Target: 35 mm, tolerance 2 mm. Preference: long back
focus (>= 16 mm, last powered vertex to sensor).

1. `os-optics-lens fields --filter design_type=camera_lens --fact image_format.image_circle_diameter_mm`:
   `records: 2`, so the image circle is checked after retrieval.
2. Specification search:

   ```
   os-optics-lens search --mode specification --filter design_type=camera_lens --filter image_format=full_frame \
     --where 'first_order.effective_focal_length_mm between_inclusive [33,37]' \
     --where 'aperture.entrance_pupil_f_number lte 2.0' --where 'image_format.image_circle_diameter_mm gte 43.27'
   ```

   `evaluated 944, MATCH 0, UNCONFIRMED 33, DOES_NOT_MATCH 911`: no record states every fact.
3. `os-optics-lens search --request brief-start.json` (request: `workflows/lens-starting-point/brief.md`):
   MATCH 1, UNCONFIRMED 11, 932 fail a hard limit. 1 `retrofocus-35-f1` MATCH, 35.00 mm, f/0.96, back
   focus 18.77 mm, track 144.3 mm; 2 `zoom-28-70-f2-af-at-35` UNCONFIRMED (`fdc` `FACT_MISSING`), f/1.95; 3-6
   Nikon 35-36 mm UNCONFIRMED (`fno` `FACT_MISSING`).
4. `os-optics-lens compare retrofocus-35-f1 zoom-28-70-f2-af-at-35 nikon-fx-ai-nikkor-35mm-f1p4s
   nikon-fx-nikon-35mm-f1p85-if-nikkor-z-35mm-f1p8-s --fields ...`: focal-length and back-focus rows are
   `comparable: false` (wavelength stated or not, cover glass in or out); f-number `missing: [2, 3]`; the zoom
   lacks back focus, track, wavelengths; the AI Nikkor's 37.27 mm back focus suits an SLR.
5. Chosen `retrofocus-35-f1`, revision 1: configuration `null`, members L01-L13 with stops `STOP` and
   `MOUNT`, no evidence. `--provenance`: an OpenSci design study re-optimized from US20250258361A1
   example 3, MIT.
6. `os-optics-lens project retrofocus-35-f1 --out retrofocus-35-f1.project.json`: `written_sha256`
   `f8aac829...4150c` = `native_project.sha256` = the file's SHA-256.
7. `os-optics project check`: `ACCEPTED`. `os-optics project paraxial ... --components Objective --wavelength-nm
   587.7218659920181`: `efl_mm` 35.0027. `os-optics project evaluate`: `COMPLETED`, `requirements.declared`
   false. `os-optics-kit field-points retrofocus-35-f1.project.json --plane Sensor --out field-points
   --angles-deg 0,10`: refused, `STOP_AMBIGUOUS`.
8. Hand-off `work.json` + `work.source.json`; `os-optics-kit edit work.json --describe` lists `Objective`,
   `AxialSource`, `Sensor`. Added target `focus_d` (`waist_distance_x_mm` at `Sensor`, `AxialSource`,
   587.72 nm, 0 +/- 0.05 mm), ran with `edit --run`: `MET`, -0.0087 mm (the axial evaluation beam's waist,
   not the full aperture's best focus).

Not run-assessed: f-number, back focus (record facts; cover glass included), image circle (unknown). Departures:
f/0.96 is far faster than needed; a 144 mm track. Reference layout `patent-us20250258361a1-ex03`:
`workflows/lens-starting-point/reference-layout.md`.
