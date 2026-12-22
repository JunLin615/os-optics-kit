# Auditing a prescription import

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/prescription-import.md)

Use `import-prescription` to open .zmx, .seq or .len files. Without options it keeps the installed Engine's
reader defaults. A directory is scanned for these three suffixes only. Keep stdout for a single input or
`import-report.json` for a directory to retain the diagnostic record.

```sh
os-optics-kit import-prescription objective.zmx --audit --unknown-glass refuse
os-optics-kit import-prescription lenses --out projects --agf-map materials.json
```

`--audit` adds the following information to a successful reply or each imported source in the directory report.
The options for glass policy, local AGF files, full rims and camera focus also enable it.

| Field in `audit` | Meaning |
| --- | --- |
| `reader` | The Engine's report, including the source digest, glass selections, ordered members and located warnings when available. A null report means the reader does not expose one. |
| `project_hash` | Identity of the complete saved Project, including non-optical edits. |
| `identities` | One entry per configuration, or one entry with `configuration_id` null. The Engine's `prescription_hash` identifies the selected optical state, including material laws. A missing capability or unrepresentable state leaves that hash null. Check any `problems`. |

The hashes test exact identity. Use the underlying values to judge numerical agreement after rounding or a change
of reference frame. The Project can be valid even when a sequential export cannot represent it.

## Material selection and mechanical limits

Use `--catalog FILE` for a public catalog. The Engine policy for unknown glass can be set to `refuse`,
`substitute` or `substitute_any_maker`. Check `reader.glasses` for the name written, the selected id and any
replacement. A material table supplied in a file takes precedence where the reader supports it.

For local AGF data, replace the digest below with the full SHA-256 for your trusted file and save the map as
`materials.json` beside it. Each `sources` key is a catalog tag. Paths stay within the map directory. State
`encoding` on the source for legacy text. `manufacturer` is optional. Use your own catalog version and replace
the sample ids and designations with ones present in your files.

```json
{
  "catalog_version": "2025-01-01.1",
  "sources": {
    "LAB": {"path": "local.agf", "sha256": "<trusted SHA-256 of the file>", "manufacturer": "Lab"}
  },
  "materials": {"GLASS-A": "LAB:DEMO"},
  "substitutions": {"OLD-GRADE": "GLASS-A"}
}
```

`--agf-map` selects only the named records. Omit `substitutions` to prohibit replacements. The map cannot be
combined with `--catalog` or an automatic substitution policy. Digest, selection and decoding errors refuse the
catalog before any output cleanup. Keep private source files local. A Project embeds material information.

Review `reader.members[].profiled_edges` when a face has a separate curved profile end. The clear radius controls
transmission. The stated mechanical radius can extend beyond the native glass outline. In that case
`MECHANICAL_RIM_NOT_MODELLED` flags the difference. Use `--require-full-rims` to refuse it. Trace and inspect
clearances separately before using the result for mechanical work.

## A five-line camera example

The optional `--rx-focus` adapter reads one JSON file using the following example's conventions.
It feeds the Engine's ordinary sequential prescription and writes a native Project.
Save this synthetic example as `rx.json`.

```json
{
  "units": "mm", "half_angle": 5, "image_z": 17.5,
  "focus": {"inf": 0, "100": 0.16, "1000": 0.018, "2000": 0.008, "5000": 0.003},
  "surfaces": [
    {"id":"front", "type":"lens", "z":0, "c":0.05, "k":-0.4, "a":[1e-6,0,0,0,0,0,0,-1e-24], "sd":3, "profile_end":3.1, "edge":3.4, "mat":"DEMO", "n":[1.53,1.52,1.51,1.5,1.49]},
    {"id":"rear", "type":"lens", "z":2, "c":-0.05, "k":0, "a":[], "sd":3, "mat":"AIR", "n":[1,1,1,1,1]},
    {"id":"iris", "type":"stop", "z":5, "c":0, "k":0, "a":[], "sd":1, "mat":"AIR", "n":[1,1,1,1,1]},
    {"id":"window", "type":"cover", "z":13, "c":0, "k":0, "a":[], "sd":3, "mat":"DEMO", "n":[1.53,1.52,1.51,1.5,1.49]},
    {"id":"exit", "type":"cover", "z":13.4, "c":0, "k":0, "a":[], "sd":3, "mat":"AIR", "n":[1,1,1,1,1]}
  ]
}
```

```sh
os-optics-kit import-prescription rx.json --rx-focus inf --out far.json
os-optics-kit import-prescription rx.json --rx-focus 100 --out near.json
os-optics project check near.json
os-optics project pupil near.json --source SRC1 --wavelength-nm 546 --sample 0 0 --sample 0 0.5
```

- The rows follow +Z, with separate two-face lenses, one plane stop and a final plane cover pair.
  `z` is the absolute vertex in mm. The first vertex becomes the origin. `c` is signed curvature in 1/mm,
  `k` the conic constant and `a` the even sag coefficients from A4 in mm raised to one minus the order.
  The final nonzero entry on the front face is A18. `sd`, `profile_end` and `edge` are radii in mm.
- `mat` and `n` describe the medium after the face. The samples correspond to 436, 486, 546, 587 and 656 nm,
  weighted 1, 2, 3, 2, 1 with 546 nm primary. The numerical convention is 20 °C, 0 Pa, surrounding index 1
  and zero bulk absorption. The five indices are used directly. No external catalog is consulted.
- `image_z` and the vertices are specified at infinity. A focus key is `inf` or the exact positive object
  distance in mm, measured from the first vertex. No interpolation occurs. The offset applies equally to the
  cover and image. At 100 mm the gap after the stop becomes 8.16 mm, the cover stays 0.4 mm thick and the
  cover-to-image gap stays 4.1 mm.
- The probes use the axis and `half_angle` in degrees. At distance D the latter has object height
  −D tan(half_angle). Inspect `project pupil` observations for actual crossings. Paraxial aiming can miss a
  wide field's physical stop. A normalized entrance-pupil sample need not have the same fractional stop height.

Before writing, the adapter extracts the surface table from the Project payload and checks positions, spacings,
stop, clear and profile radii, curvature, even terms, media, five samples, probe fields and environment.
A mismatch refuses the output. `audit.reader.case` retains the focus table, selection, source origin, field
definitions, read-back diagnostics and names of metadata outside the Project. Other focuses stay in this
record. Each invocation writes just the selected state.

## Engine support

The optional features use `read_agf_catalog`, `project_from_prescription`, `require_full_rims` and
`prescription_identity` where available in [OS Optics](https://github.com/JunLin615/os-optics).
An unavailable requested import option gives `ENGINE_UNSUPPORTED`. To use matching source trees, install the
Engine in the same environment as the Kit and check the Kit's supported version range.

```sh
python -m pip install "os-optics @ git+https://github.com/JunLin615/os-optics.git@main"
```
