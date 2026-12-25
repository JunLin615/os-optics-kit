"""``cases/dfx-review``: the commands of its page give the rows the page shows, and verifying the case runs no checker."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from os_optics_kit import cli

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "cases" / "dfx-review"
#: a table row of a rule: rule id, subject and measured number
ROW = re.compile(r"^\| `(\w+(?:\.\w+)+)` \| ([^|]+?) \| (-?[0-9.]+)", re.MULTILINE)


def reported(directory: Path) -> dict[tuple[str, str], float]:
    """The rows of a report that miss their limit, with the measured value."""

    rows = json.loads((directory / "dfx.json").read_text(encoding="utf-8"))["rows"]
    return {(row["rule_id"], row["subject"]["id"]): float(row["metric"]["value"]) for row in rows
            if row["outcome"] in ("ADVISORY", "MANUAL_REVIEW", "FAIL")}


@unittest.skipUnless(find_spec("os_optics"), "needs the Engine")
class DfxReview(unittest.TestCase):
    def test_the_documented_commands_give_the_rows_of_both_pages(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(CASE / "project.json"),
                            "--out-dir", str(tmp / "run")], check=True, capture_output=True)
            self.assertEqual(cli.main(["dfx", "check", str(tmp / "run"), "--requirements",
                                       str(CASE / "data/requirements.json"), "--out", str(tmp / "dfx")]), 0)
            self.assertEqual(cli.main(["dfx", "check", str(CASE / "data/short-spacer.json"), "--family", "dfa",
                                       "--out", str(tmp / "spacer")]), 0)
            found = {**reported(tmp / "dfx"), **reported(tmp / "spacer")}
        for name in ("README.md", "README.zh-CN.md"):
            shown = {(rule, subject): value for rule, subject, value in ROW.findall(
                (CASE / name).read_text(encoding="utf-8"))}
            self.assertEqual(set(shown), set(found), name)
            for key, value in shown.items():
                decimals = len(value.partition(".")[2])
                self.assertEqual(float(value), round(found[key], decimals), (name, key))

    def test_the_short_spacer_differs_from_the_project_only_in_the_place_of_l2(self) -> None:
        design, short = (json.loads((CASE / name).read_text(encoding="utf-8"))
                         for name in ("project.json", "data/short-spacer.json"))
        places = [next(c for c in document["components"] if c["instance_id"] == "L2")["nominal_pose"]["position_mm"]
                  for document in (design, short)]
        self.assertAlmostEqual(places[0][2] - places[1][2], 0.2)
        places[1][2] = places[0][2]
        self.assertEqual(design, short)

    def test_verifying_the_case_does_not_load_the_checker(self) -> None:
        script = ("import sys\nfrom os_optics_kit import cli\n"
                  "code = cli.main(['cases', 'verify', 'dfx-review'])\n"
                  "loaded = [m for m in sys.modules if m.startswith('os_optics_kit.dfx')]\n"
                  "sys.exit(code or (f'loaded {loaded}' if loaded else 0))\n")
        result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
