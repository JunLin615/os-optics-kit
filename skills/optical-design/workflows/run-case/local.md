# Check a copied case and a candidate offline

Use an installed Kit and compatible Engine. No installed user skill, case checkout, viewer or network
is required. A case that pins catalog products needs its local catalog or a matching `--catalog FILE`.
Choose a clean copy and a separate, writable output directory.

```bash
os-optics-kit cases copy achromatic-imaging --dest lab
os-optics-kit cases verify --local lab/achromatic-imaging --out original
```

The case directory can be renamed. The output uses the name in CASE.md. The copy is checked against
the case format, image and Project digests, then rerun against expected.json and the run identity in
images.json. The JSON keeps the Engine exit next to the result. A reproduced case may deliberately
include unmet requirements. Check its individual assessments.

## Try a change with a side effect

Move the detector 0.02 mm axially and 0.15 mm laterally. Keep the original targets fixed.

```python
from pathlib import Path
from os_optics_kit import workflow_common as wc

project = wc.read_json("lab/achromatic-imaging/project.json")
position = project["observations"][0]["pose"]["position_mm"]
position[0] += 0.02
position[1] += 0.15
wc.write_json("candidate.json", project)
Path("prediction.txt").write_text("The F-line RMS should decrease.", encoding="utf-8")
```

```bash
os-optics-kit cases verify --local lab/achromatic-imaging --candidate candidate.json --prediction prediction.txt --out experiment
```

Exit 1 is expected here. The F-line RMS decreases, but the measured centroid misses its ±0.05 mm
limit. The candidate review says `KEEP_BASELINE`. Inspect the saved target values with `summary` or
`compare`. The proposal and Project bytes are copied under `experiment/achromatic-imaging/candidate/`
before the candidate run. Their SHA-256 digests and the Engine exit are in the JSON output.

A baseline mismatch skips the candidate. A completed, verified candidate meeting all unchanged
targets on the same catalog goes to `REVIEW`. Verification never replaces the baseline or executes case
scripts. It cannot reproduce third-party measurements or certify independent sampling. Attach archived
or licensed results separately with `tools/report/evidence.md`.
