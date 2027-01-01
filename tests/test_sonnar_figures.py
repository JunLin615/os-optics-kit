"""Opt in with OS_OPTICS_KIT_SLOW_TESTS=1. The full-aperture imaging request takes several minutes."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.workflow_fixtures import ROOT, requires_engine, requires_matplotlib


@requires_engine
@requires_matplotlib
@unittest.skipUnless(os.environ.get("OS_OPTICS_KIT_SLOW_TESTS") == "1", "full Sonnar imaging analysis")
class SonnarFigures(unittest.TestCase):
    def test_documented_request_and_figures(self):
        case = ROOT / "cases" / "sonnar-telephoto-lens"
        engine = [sys.executable, "-m", "os_optics"]
        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            saved = Path(tmp) / "imaging.json"
            images = Path(tmp) / "images"
            subprocess.run([*engine, "project", "run", "project.json", "--out-dir", run],
                           cwd=case, check=True, stdout=subprocess.DEVNULL)
            with saved.open("wb") as output:
                subprocess.run([*engine, "results", "imaging", run, "--monitor", "image_plane",
                                "--request", "imaging-request.json"], cwd=case, check=True, stdout=output)
            quantities = json.loads(saved.read_bytes())["quantities"]
            radii = [q for q in quantities if "encircled_radius" in q["quantity_id"]]
            self.assertEqual(len(radii), 9)
            self.assertTrue(all(q["state"] == "KNOWN" for q in radii))
            subprocess.run([sys.executable, "figures.py", run, "--imaging", saved, "--out", images],
                           cwd=case, check=True)
            for name in ("spot.png", "mtf.png"):
                self.assertTrue((images / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
