# Index saved evidence and verify a portable delivery

`os-optics-kit report --evidence INDEX.csv` reads UTF-8 CSV (an initial BOM is fine). One row is one
measurement or missing result. It neither runs a command from the index nor reclassifies a quantity.

| Columns | Meaning |
| --- | --- |
| `id,subject,project,project_sha256` | Unique item ID, measured design label, exact file path and its lowercase SHA-256. A label binds one file digest. With runs or a study, match the run label or sample ID and its saved Project bytes. |
| `metric,stage,grid` | Metric ID, measurement stage and grid or protocol. Keep search and held-out rows separate. |
| `status,value,unit` | `MEASURED` needs a value and sources. `MISSING` leaves value, assessment, sources and hashes empty. The unit can be blank for unitless results. |
| `sources,sha256` | One or more distinct files and matching SHA-256 strings in order. Separate both lists with `|`. |
| `access` | `engine`, `external` (may require a license) or `archive` for stored evidence only. |

Optional columns are `scope,assessment,command,notes,cohort,numerator,denominator`. A count uses
`value=N/D` with 0 ≤ N ≤ D and D positive. If provided, both count columns must agree with it.
One cohort within a stage uses one denominator. Keep physical quantities such as energy in separate
rows. A reused holdout becomes a regression check. A report cannot establish independent sampling.

Paths use forward slashes relative to the CSV. Use regular files underneath that directory. The
report's artifact paths are relative to the report, while item paths stay relative to its index.

## Small example

```bash
os-optics-kit cases copy ideal-lens-focus --dest lab
```

Build one row from its recorded target assessment.

```python
from pathlib import Path
from os_optics_kit import workflow_common as wc

root = Path("lab/ideal-lens-focus")
src = root / "expected.json"
row = dict(id="one", subject="focus", project="project.json",
           project_sha256=wc.sha256_file(root / "project.json"),
           metric="spot_radius.assessment", stage="baseline", grid="case targets",
           status="MEASURED", value=wc.read_json(src)["targets"]["spot_radius"],
           unit="", sources=src.name, sha256=wc.sha256_file(src), access="archive")
wc.write_csv(root / "items.csv", [row], list(row))
```

```bash
os-optics-kit report --evidence lab/ideal-lens-focus/items.csv --out review --bundle review.zip
os-optics-kit report --verify review.zip
```

Only standalone indexes can be bundled. Inspect every named file for permission to share it.
The new ZIP contains exactly those files, the index and the two reports. Verification reads each
member to EOF for CRC and checks the artifact list, links, SHA-256 and item contents. After extraction
pass the directory to `--verify`. Supply a trusted `--sha256` to check the ZIP digest or, for a
directory, the `report_sha256` returned at build time. Internal consistency alone cannot establish origin.
