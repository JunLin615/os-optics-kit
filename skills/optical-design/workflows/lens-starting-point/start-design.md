# lens-starting-point: start a design from a record

## Inspect the chosen record

- `os-optics-lens inspect ID`: identity, `native_project` (path, `sha256`, `engine_version`), `configurations`,
  `facets`, `fact_keys`, evidence section names and `next` (the follow-up commands).
- `--fields K1,K2`: values with unit, basis and conditions. `--prescription summary`: members and positions,
  surfaces per member, materials, observation planes (`full`: radii, aspheres; raise `--max-output-bytes`).
- `--evidence all`: supporting analyses (none on the example's records). `original_reference`: a patent, paper or
  textbook citation (none on a self-built design); `--provenance` is the deliberate citation lookup. Each
  record's attribution and notices: the os-optics-lens distribution's license file `licenses/attributions.json`.
- A record with configurations (zoom, focus): `inspect ID --configuration CONF`, `compare ID@CONF1 ID@CONF2`.

## Retrieve and check

```
os-optics-lens project ID --out P.json   # result.written_sha256 equals inspect's native_project.sha256
os-optics project check P.json           # status ACCEPTED; catalog_version null: declared models, no catalog
```

A Project that pins catalog products needs the catalog release it names. The record's `engine_version` is the
one it was made with; `project check` decides whether this engine accepts it.

## Baseline

```
os-optics project paraxial P.json --components LENS_ID --wavelength-nm W   # system efl_mm, bfl_mm, focal points
os-optics project evaluate P.json                                          # plane readings, requirements
os-optics project run P.json --out-dir RUN
```

Without targets a run assesses no requirement (`requirements.declared` false, status `UNKNOWN`, exit 0): report
the execution and the readings, never a pass. Field coverage: `tools/field-points.md` (it aims at one aperture
stop; a Project with two, such as a stop and a mount, is refused `STOP_AMBIGUOUS`).

## Editable hand-off

1. `cp P.json WORK.json`; keep `P.json` as the record's bytes.
2. Write `WORK.source.json` next to it:

   ```json
   {"record_id": "ID", "revision": 1, "native_project_sha256": "...", "lens_snapshot": "...",
    "lens_version": "...", "provenance": {"type": "...", "reference": "...", "locator": "..."},
    "license": {"expression": "MIT", "notices": ["LICENSE"], "attribution": "...", "redistribution": "..."},
    "brief": "brief.json"}
   ```

3. `os-optics-kit edit WORK.json --describe`, then `--ids A,B` for values, units, frames and operations.
4. Add the brief's own targets that an engine metric reads (`os-optics results metrics --name M`) as
   `add_target` operations, and run them:

   ```
   os-optics-kit edit WORK.json --edits targets.json --out WORK-T.json --run RUN-T
   os-optics-kit summary RUN-T
   ```

   Quote `MET` or `UNMET` only from that run. Brief items without a target metric (focal length, f-number, image
   circle, back focus) stay checks: name how each was established (paraxial, record fact, field tool) or call it
   unknown.
5. Continue with `tools/edit.md` (`set_optical_model_value` for radii and gaps), `tools/sweep.md`,
   `tools/optimize.md` or `tools/study.md`; cite the source record with every result.
