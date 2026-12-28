"""Angles of incidence of a saved run's rays (``dfx.incidence``): real runs against the angles a hand calculation gives
(a sphere, a tilted plate, both faces), the coating's own range, and every reason a surface is not evaluated."""

from __future__ import annotations

import copy
import json
import math
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
import unittest

from tests import lens_export_fixtures as lx
from tests.workflow_fixtures import TempDir, invoke, requires_engine

from os_optics_kit import dfx_tool
from os_optics_kit.dfx import incidence
from os_optics_kit.dfx.model import BOUNDED, EXACT, MISSING_INPUT, NOT_APPLICABLE, UNRESOLVED

TILT_DEG = 40.0


def coating(coating_id: str, low: str, high: str, reference: str = "AIR_EQUIVALENT") -> dict:
    record = copy.deepcopy(lx.COATINGS[0])
    record.update(coating_id=coating_id, aoi_reference=reference,
                  valid_aoi_deg={"min_deg": low, "max_deg": high, "status": "DESIGN_BASIS"})
    return record


def steep_project() -> dict:
    """A 5 mm beam (1/e^2 radius) on a steep biconvex lens ``L1``, a plate ``W`` tilted by 40 deg about x and a
    cemented doublet ``D1`` with a bare last surface."""

    steep = lx.sequence("L1", "Steep biconvex", [
        lx.surface("S1", "0", clear="7", radius="16", coating_id="AR-RANGE"),
        lx.surface("S2", "5", clear="7", radius="-40", coating_id="AR-ONE")], ["N-BK7"], edge="8")
    plate = lx.sequence("W", "Plate", [
        lx.surface("S1", "0", clear="12", coating_id="AR-GLASS"),
        lx.surface("S2", "2", clear="12", coating_id="AR-RANGE")], ["N-BK7"], edge="12.5")
    window = lx.component("W", "W", 14.0, role="window")
    half = math.radians(TILT_DEG / 2)
    window["nominal_pose"]["quaternion_wxyz"] = [math.cos(half), math.sin(half), 0.0, 0.0]
    source = lx.source()
    source["source_model"]["waist_radius_mm"] = 5.0
    doublet = lx.cemented_doublet("D1")
    del doublet["model"]["surfaces"][2]["coating_id"]
    return lx.project([source, window, lx.component("L1", "L1", -10.0), lx.component("D1", "D1", 40.0)],
                      [steep, plate, doublet], [lx.observation("image", 60.0)],
                      coatings=[*lx.COATINGS, coating("AR-RANGE", "0", "20"), coating("AR-ONE", "10", "10"),
                                coating("AR-GLASS", "0", "30", "INCIDENT_MEDIUM")])


def run(document: dict, directory: Path, *extra: str) -> Path:
    """A saved run of ``document`` in ``directory/run``."""

    project = directory / "project.json"
    project.write_text(json.dumps(document), encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "os_optics", "project", "run", str(project), "--out-dir",
                           str(directory / "run"), *extra], capture_output=True, text=True, encoding="utf-8")
    assert (directory / "run" / "manifest.json").is_file(), done.stderr
    return directory / "run"


def select(path: Path, configuration: str | None = None):
    from os_optics_kit.cad import lens_source

    return lens_source.read_selection(path, [], all_lenses=True, configuration=configuration)


def by_surface(measurements: list) -> dict:
    return {(m.metric_id, m.subject.subject_id): m for m in measurements}


@requires_engine
class SavedRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.context = TempDir()
        cls.tmp = cls.context.__enter__()
        cls.addClassCleanup(cls.context.__exit__, None, None, None)
        cls.run_dir = run(steep_project(), cls.tmp)
        cls.selection = select(cls.run_dir)
        cls.document = json.loads((cls.run_dir / "ray_data.json").read_text(encoding="utf-8"))
        cls.rows = cls.measure(cls.document)

    @classmethod
    def measure(cls, document: dict, sources: tuple[str, ...] = ("SRC",)) -> dict:
        rays = incidence.RunRays(document, sources=sources)
        return by_surface(incidence.measure(cls.selection.parts, cls.selection.bodies, rays))

    def value(self, metric: str, subject: str) -> float:
        measured = self.rows[metric, subject]
        self.assertEqual(measured.state, EXACT, measured)
        return float(measured.value)

    def test_a_collimated_beam_on_a_sphere(self) -> None:
        # sin(angle) = height / radius, the highest recorded ray being the steepest
        row = self.rows[incidence.INCIDENCE, "L1/S1"]
        height = float(row.details["largest_ray_height_mm"])
        self.assertGreater(height, 5.0)
        self.assertAlmostEqual(float(row.value), math.degrees(math.asin(height / 16)), places=3)
        self.assertEqual(float(row.details["chief_angle_deg"]), 0.0)
        self.assertEqual(row.details["clear_radius_mm"], "7")

    def test_every_value_says_how_far_out_the_rays_reach(self) -> None:
        row = self.rows[incidence.INCIDENCE, "L1/S1"]
        height = float(row.details["largest_ray_height_mm"])
        share = min(height / 7, 1.0)
        self.assertEqual(row.covers, f"the {row.details['rays']} recorded rays, out to r = "
                                     f"{row.details['largest_ray_height_mm']} mm of the 7 mm clear radius "
                                     f"({100 * share:.0f} %)")
        self.assertAlmostEqual(float(row.details["covered_fraction_of_clear_radius"]), share, places=6)
        self.assertEqual(self.rows[incidence.EXCESS, "L1/S1"].covers, row.covers)
        out = self.tmp / "covers"
        code, _, err = invoke(dfx_tool.main, ["check", str(self.run_dir), "--rule", "FAB.AOI.MAX", "--out", str(out)])
        self.assertEqual(code, 0, err)
        report = json.loads((out / "dfx.json").read_text(encoding="utf-8"))
        checked = next(r for r in report["rows"] if r["subject"]["id"] == "L1/S1")
        self.assertTrue(checked["message"].endswith(f" It holds for {row.covers}."), checked["message"])
        self.assertEqual(checked["details"]["covers"], row.covers)
        self.assertIn(f"holds for {row.covers}", (out / "dfx.md").read_text(encoding="utf-8"))
        self.assertEqual(incidence.covered(3, 2.5, None), "the 3 recorded rays, out to r = 2.5 mm; the Project states "
                                                          "no clear radius for the surface")
        self.assertTrue(incidence.covered(3, 2.5, Decimal(5), rectangular=True).endswith(
            "of the 5 mm clear radius (the half diagonal of the rectangular clear aperture) (50 %)"))

    def test_the_far_face_reads_its_angle_in_air(self) -> None:
        # refraction at both faces by hand, for the ray the row names
        row = self.rows[incidence.INCIDENCE, "L1/S2"]
        path = self.document["paths"][0]
        ray = next(r for r in path["pupil"]["rays"] if f"pupil {r['ray_index']}" == row.details["at"]["ray"])
        k = ray["surface_ids"].index("L1/S2")
        x, y, _ = ray["points_mm"][k]
        normal = [x / 40, y / 40, math.sqrt(1 - (x * x + y * y) / 1600)]  # back surface, R = -40
        leaving = math.degrees(math.acos(sum(a * b for a, b in zip(ray["directions"][k], normal))))
        self.assertAlmostEqual(float(row.value), leaving, places=6)
        arriving = math.degrees(math.acos(sum(a * b for a, b in zip(ray["directions"][k - 1], normal))))
        self.assertGreater(leaving, arriving + 1)

    def test_a_tilted_plate_reads_alike_on_both_faces(self) -> None:
        for face in ("W/S1", "W/S2"):
            self.assertAlmostEqual(float(self.rows[incidence.INCIDENCE, face].details["chief_angle_deg"]), TILT_DEG,
                                   places=6)
        self.assertAlmostEqual(self.value(incidence.INCIDENCE, "W/S1"), self.value(incidence.INCIDENCE, "W/S2"), 6)

    def test_the_coating_s_own_range(self) -> None:
        steepest = self.value(incidence.INCIDENCE, "L1/S1")
        self.assertAlmostEqual(self.value(incidence.EXCESS, "L1/S1"), max(0.0, steepest - 20), places=6)
        self.assertGreater(self.value(incidence.EXCESS, "W/S2"), 20)
        single = self.rows[incidence.EXCESS, "L1/S2"]
        self.assertEqual((single.state, single.reason), (MISSING_INPUT, "COATING_STATES_ONE_ANGLE"))
        # a range in the incident medium is compared with the arriving angle: air at the front face
        self.assertAlmostEqual(self.value(incidence.EXCESS, "W/S1"), self.value(incidence.INCIDENCE, "W/S1") - 30, 6)

    def test_uncoated_and_cemented_surfaces(self) -> None:
        cemented = self.rows[incidence.INCIDENCE, "D1:G1/S2"]
        self.assertEqual((cemented.state, cemented.reason), (NOT_APPLICABLE, "CEMENTED_SURFACE"))
        uncoated = self.rows[incidence.EXCESS, "D1:G2/S3"]
        self.assertEqual((uncoated.state, uncoated.reason), (NOT_APPLICABLE, "NO_COATING"))
        self.assertEqual(uncoated.context["coating_kind"], "NONE")

    def test_rays_the_run_did_not_record_leave_a_lower_bound(self) -> None:
        chief_only = copy.deepcopy(self.document)
        chief_only["recording"] = "summary"
        for path in chief_only["paths"]:
            del path["pupil"]["rays"]
        for rows, reason in ((self.measure(chief_only), "PUPIL_RAYS_NOT_RECORDED"),
                             (self.measure(self.document, ("LAMP", "SRC")), "SOURCE_RAYS_NOT_RECORDED")):
            row = rows[incidence.INCIDENCE, "W/S1"]
            self.assertEqual((row.state, row.reason, row.lower, row.upper), (BOUNDED, reason, row.value, None))

    def test_the_kept_rays_of_an_emitter_leave_a_lower_bound(self) -> None:
        project = steep_project()
        project["components"][0]["source_model"] = {
            "model_kind": "EXTENDED_EMITTER", "wavelength_nm": 587.6, "power_w": 0.001, "angular_law": "LAMBERTIAN",
            "emitting_surface": {"shape": "DISC", "diameter_mm": 2.0}, "sampling": {"sample_count": 4096, "seed": 1}}
        directory = self.tmp / "emitter"
        directory.mkdir()
        document = json.loads((run(project, directory) / "ray_data.json").read_text(encoding="utf-8"))
        self.assertLess(len(document["paths"]), 4096)
        row = self.measure(document)[incidence.INCIDENCE, "L1/S1"]
        self.assertEqual((row.state, row.reason, row.upper), (BOUNDED, "SOURCE_RAYS_SAMPLED", None))

    def test_physical_chief_is_decided_at_each_arrival(self) -> None:
        document = copy.deepcopy(self.document)
        for path in document["paths"]:
            path["chief"].pop("physical", None)
        legacy = self.measure(document)
        for path in document["paths"]:
            ids = path["chief"]["surface_ids"]
            path["chief"]["physical"] = [i != "L1/S2" for i in ids]
        rows = self.measure(document)
        for face in ("L1/S1", "L1/S2"):
            before = legacy[incidence.INCIDENCE, face].details
            after = rows[incidence.INCIDENCE, face].details
            self.assertIsNotNone(before["chief_angle_deg"])
            if face == "L1/S1":
                self.assertEqual(after, before)
            else:
                self.assertIsNone(after["chief_angle_deg"])
                self.assertEqual(after["rays"], before["rays"] - 1)

    def test_stopped_and_missing_rays(self) -> None:
        document = copy.deepcopy(self.document)
        for path in document["paths"]:
            path.update(termination_surface_id="L1/S1")
            for ray in (path["chief"], *path["pupil"]["rays"]):
                for key in ("surface_ids", "points_mm", "directions"):
                    ray[key] = ray[key][:2]
            for ray in path["pupil"]["rays"]:
                ray.update(end="STOPPED_AT_SURFACE", end_surface_id="L1/S1")
        for face in ("L1/S1", "W/S1"):
            row = self.measure(document)[incidence.INCIDENCE, face]
            self.assertEqual((row.state, row.reason), (MISSING_INPUT, "NO_RAY_AT_SURFACE"))

    def test_points_of_another_geometry_are_refused(self) -> None:
        moved = copy.deepcopy(self.document)
        for path in moved["paths"]:
            for ray in (path["chief"], *path["pupil"]["rays"]):
                ray["points_mm"] = [[x, y, z + 0.5] for x, y, z in ray["points_mm"]]
        row = self.measure(moved)[incidence.INCIDENCE, "L1/S1"]
        self.assertEqual((row.state, row.reason), (UNRESOLVED, "RAY_OFF_SURFACE"))

    def report(self, *argv: str) -> dict:
        out = self.tmp / "out"
        code, _, err = invoke(dfx_tool.main, ["check", *argv, "--family", "dfm", "--out", str(out), "--overwrite"])
        self.assertEqual(code, 0, err)
        return json.loads((out / "dfx.json").read_text(encoding="utf-8"))

    def outcomes(self, report: dict, rule: str) -> dict:
        return {row["subject"]["id"]: (row["outcome"], row["reason"]) for row in report["rows"]
                if row["rule_id"] == rule}

    def test_the_command_reads_a_current_run_only(self) -> None:
        report = self.report(str(self.run_dir))
        angles = self.outcomes(report, "FAB.AOI.MAX")
        self.assertEqual(angles["W/S1"], ("ADVISORY", "LIMIT_NOT_MET"))
        self.assertEqual(angles["D1:G2/S3"], ("PASS", None))
        self.assertEqual(self.outcomes(report, "FAB.AOI.RANGE")["W/S2"], ("ADVISORY", "LIMIT_NOT_MET"))
        project = self.tmp / "project.json"
        self.assertEqual(self.outcomes(self.report(str(project)), "FAB.AOI.MAX"),
                         {"surfaces": ("NOT_EVALUATED", "NO_SAVED_RUN")})
        edited = steep_project()
        edited["components"][1]["nominal_pose"]["position_mm"][2] += 0.5
        other = self.tmp / "edited.json"
        other.write_text(json.dumps(edited), encoding="utf-8")
        self.assertEqual(self.outcomes(self.report(str(self.run_dir), "--project", str(other)), "FAB.AOI.MAX"),
                         {"surfaces": ("NOT_EVALUATED", "RUN_NOT_CURRENT")})


def bypassed_project() -> dict:
    """A 7 mm beam of which the outer rays pass the 9 mm lens ``A`` and meet the large lens ``B`` directly."""

    small = lx.sequence("A", "Small plate", [lx.surface("S1", "0", clear="4"), lx.surface("S2", "2", clear="4")],
                        ["N-BK7"], edge="4.5")
    large = lx.sequence("B", "Large lens", [lx.surface("S1", "0", clear="12", radius="16", coating_id="AR-RANGE"),
                                            lx.surface("S2", "10", clear="12")], ["N-BK7"], edge="12.5")
    source = lx.source()
    source["source_model"]["waist_radius_mm"] = 7.0
    return lx.project([source, lx.component("A", "A", -10.0), lx.component("B", "B", 0.0)], [small, large],
                      [lx.observation("image", 60.0)], coatings=[coating("AR-RANGE", "0", "20")])


def skirted_project() -> dict:
    """The same beam and lenses with ``A`` moved 8 mm off the axis: the chief ray goes past it to ``B`` while the edge
    of the beam on the +x side meets ``A`` first, rays the Engine does not follow past their launch."""

    document = bypassed_project()
    document["components"][1]["nominal_pose"]["position_mm"][0] = 8.0
    return document


def parted_and_continued(document: dict) -> tuple[list, list]:
    """The pupil rays of root paths that part from their chief ray (``NOT_FOLLOWED``), and those of them a branch of the
    same path records again from the surface they were to meet next (same pupil sample)."""

    branch_rays = {(p["parent_path_id"], r["ray_index"], r["surface_ids"][1]) for p in document["paths"]
                   if p.get("parent_path_id") for r in p["pupil"]["rays"] if len(r["surface_ids"]) > 1}
    parted = [(p["path_id"], r) for p in document["paths"] if p.get("parent_path_id") is None
              for r in p["pupil"]["rays"] if r["end"] == "NOT_FOLLOWED"]
    return [r for _, r in parted], [r for path_id, r in parted
                                    if (path_id, r["ray_index"], r["next_surface_id"]) in branch_rays]


def check(run_dir: Path, out: Path) -> dict:
    code, _, err = invoke(dfx_tool.main, ["check", str(run_dir), "--rule", "FAB.AOI.MAX,FAB.AOI.RANGE", "--out",
                                          str(out)])
    assert code == 0, err
    return {(r["rule_id"], r["subject"]["id"]): r for r in
            json.loads((out / "dfx.json").read_text(encoding="utf-8"))["rows"]}


@requires_engine
class RaysThatPartFromTheChief(unittest.TestCase):
    def test_a_lens_they_reach_unrecorded_never_meets_a_limit(self) -> None:
        with TempDir() as tmp:
            run_dir = run(skirted_project(), tmp)
            document = json.loads((run_dir / "ray_data.json").read_text(encoding="utf-8"))
            parted, continued = parted_and_continued(document)
            self.assertIn("A/S1", {r["next_surface_id"] for r in parted})
            self.assertEqual(continued, [])  # no branch follows the light that meets a lens the chief ray passes
            rows = check(run_dir, tmp / "out")
            for face in ("A/S1", "A/S2"):  # no recorded ray crosses the plate: no outcome, not a PASS
                row = rows["FAB.AOI.MAX", face]
                self.assertEqual((row["metric"]["state"], row["metric"]["reason"], row["outcome"]),
                                 (MISSING_INPUT, "RAYS_NOT_FOLLOWED", "NOT_EVALUATED"), face)
            # behind the plate B's faces miss the rays it turned: lower bounds, under the limit not a PASS ...
            row = rows["FAB.AOI.MAX", "B/S2"]
            self.assertEqual((row["metric"]["state"], row["metric"]["reason"], row["outcome"]),
                             (BOUNDED, "RAYS_NOT_FOLLOWED", "NOT_EVALUATED"))
            # ... and over it a finding: the rays on the other side already pass B/S1 at asin(r / 16 mm) > 30 deg
            for rule in ("FAB.AOI.MAX", "FAB.AOI.RANGE"):
                row = rows[rule, "B/S1"]
                self.assertEqual((row["metric"]["state"], row["metric"]["reason"], row["outcome"]),
                                 (BOUNDED, "RAYS_NOT_FOLLOWED", "ADVISORY"), rule)

    def test_light_beside_a_lens_is_measured_in_the_branch_that_follows_it(self) -> None:
        """An Engine that traces the light beside a lens smaller than the beam as a branch of its own (os-optics
        d1a2aeb, issue 28) records the rays that part from the chief ray there again: the large lens is measured
        over every ray, the steepest at the beam's edge -- asin(h / R) of a ray parallel to the axis at height h on a
        sphere of radius R = 16 mm."""

        with TempDir() as tmp:
            run_dir = run(bypassed_project(), tmp)
            document = json.loads((run_dir / "ray_data.json").read_text(encoding="utf-8"))
            parted, continued = parted_and_continued(document)
            self.assertEqual({r["next_surface_id"] for r in parted}, {"B/S1"})
            if not continued:
                self.skipTest("this Engine does not follow the light beside a lens (before os-optics d1a2aeb)")
            self.assertEqual(len(continued), len(parted))
            rows = check(run_dir, tmp / "out")
            steepest = max(math.degrees(math.asin(math.hypot(*r["points_mm"][0][:2]) / 16.0)) for r in parted)
            self.assertGreater(steepest, 30.0)
            for rule, value in (("FAB.AOI.MAX", steepest), ("FAB.AOI.RANGE", steepest - 20.0)):
                row = rows[rule, "B/S1"]
                self.assertEqual((row["metric"]["state"], row["outcome"], row["reason"]),
                                 (EXACT, "ADVISORY", "LIMIT_NOT_MET"), rule)
                self.assertAlmostEqual(float(row["metric"]["value"]), value, places=6)
            self.assertEqual(rows["FAB.AOI.MAX", "B/S2"]["metric"]["state"], EXACT)
            self.assertEqual(rows["FAB.AOI.MAX", "A/S1"]["outcome"], "PASS")  # they never meet the small plate

    def test_beside_reference_does_not_set_the_lower_coating_angle(self) -> None:
        # Aim the tilted beam at the centre of curvature of B/S1 (z = 16 mm). Only the
        # reference axis goes straight through A to B at normal incidence. A bends the real chief.
        document = bypassed_project()
        document["optical_models"][0]["model"]["surfaces"][0]["radius_mm"] = "8"
        tilt = math.radians(3)
        document["components"][0]["nominal_pose"].update(
            position_mm=[-36 * math.tan(tilt), 0, -20], quaternion_wxyz=[math.cos(tilt / 2), 0, math.sin(tilt / 2), 0])
        document["model_coatings"] = [coating("AR-RANGE", "0.5", "60")]
        with TempDir() as tmp:
            run_dir = run(document, tmp)
            rays = json.loads((run_dir / "ray_data.json").read_text(encoding="utf-8"))
            if "physical" not in rays["paths"][0]["chief"]:
                self.skipTest("this Engine does not mark physical chief rays")
            beside = next(p for p in rays["paths"] if p["branch_kind"] == "BESIDE")
            chief = beside["chief"]
            self.assertFalse(chief["physical"][chief["surface_ids"].index("B/S1")])
            rows = check(run_dir, tmp / "out")
            row = rows["FAB.AOI.RANGE", "B/S1"]
            self.assertEqual((row["metric"]["state"], row["outcome"]), (EXACT, "PASS"))
            self.assertEqual(float(row["metric"]["value"]), 0.0)
            at = row["details"]["at"]
            self.assertNotEqual((at["path_id"], at["ray"]), (beside["path_id"], "chief"))
            for face in ("B/S1", "B/S2"):
                pupils = sum(face in r["surface_ids"] for p in rays["paths"] for r in p["pupil"]["rays"])
                details = rows["FAB.AOI.MAX", face]["details"]
                self.assertEqual(details["rays"], pupils + 1)  # all pupils and one physical chief
                self.assertIsNotNone(details["chief_angle_deg"])

    def test_an_observation_plane_before_the_lens_does_not_hide_the_branch(self) -> None:
        """A monitor plane between the bypassed plate and the large lens (issue 334): the branch that follows the light
        beside the plate records the plane first and the lens behind it, so it is matched from the first surface after
        the branch point that is not an observation plane, and the lens is measured over every ray."""

        document = bypassed_project()
        document["observations"].append(lx.observation("monitor", -4.0))
        with TempDir() as tmp:
            run_dir = run(document, tmp)
            rays = json.loads((run_dir / "ray_data.json").read_text(encoding="utf-8"))
            parted = [r for p in rays["paths"] if p.get("parent_path_id") is None for r in p["pupil"]["rays"]
                      if r["end"] == "NOT_FOLLOWED"]
            self.assertEqual({r["next_surface_id"] for r in parted}, {"B/S1"})
            branch_firsts = {r["surface_ids"][1] for p in rays["paths"] if p.get("parent_path_id")
                             for r in p["pupil"]["rays"] if len(r["surface_ids"]) > 1}
            if not branch_firsts:
                self.skipTest("this Engine does not follow the light beside a lens (before os-optics d1a2aeb)")
            self.assertIn("observation/monitor", branch_firsts)  # the case of the issue: the plane comes first
            rows = check(run_dir, tmp / "out")
            steepest = max(math.degrees(math.asin(math.hypot(*r["points_mm"][0][:2]) / 16.0)) for r in parted)
            for rule, value in (("FAB.AOI.MAX", steepest), ("FAB.AOI.RANGE", steepest - 20.0)):
                row = rows[rule, "B/S1"]
                self.assertEqual((row["metric"]["state"], row["outcome"], row["reason"]),
                                 (EXACT, "ADVISORY", "LIMIT_NOT_MET"), rule)
                self.assertAlmostEqual(float(row["metric"]["value"]), value, places=6)
            self.assertAlmostEqual(float(rows["FAB.AOI.MAX", "B/S1"]["metric"]["value"]), 31.005, places=3)
            self.assertEqual(rows["FAB.AOI.MAX", "B/S2"]["metric"]["state"], EXACT)
            self.assertNotEqual(rows["FAB.AOI.MAX", "B/S2"]["outcome"], "NOT_EVALUATED")

    def test_a_branch_lacks_what_its_parent_lost(self) -> None:
        def path(path_id: str, parent: str | None, ids: list, rays: tuple = ()) -> dict:
            return {"path_id": path_id, "parent_path_id": parent, "chief": {"surface_ids": ids}, "pupil": {"rays": rays}}

        faces = {f"{name}/S{n}": incidence._Face(name, None, n == 1) for name in "AB" for n in (1, 2)}
        ray = {"end": "NOT_FOLLOWED", "end_surface_id": None, "next_surface_id": "B/S1"}
        lost = incidence._unfollowed(path("s", None, [None, "A/S1", "B/S1", "B/S2", "C/S1"], (ray,)), faces, set())
        self.assertEqual(lost, {"B/S1", "B/S2", "C/S1"})
        self.assertEqual(incidence._unfollowed(path("s.0", "s", ["B/S2", "D/S1"]), faces, lost), {"B/S2", "D/S1"})
        self.assertEqual(incidence._unfollowed(path("s.1", "s", ["A/S1", "D/S1"]), faces, lost), set())

    def test_a_branch_that_records_a_parted_ray_again_follows_it(self) -> None:
        def path(path_id: str, parent: str | None, ids: list, rays: tuple = ()) -> dict:
            return {"path_id": path_id, "parent_path_id": parent, "chief": {"surface_ids": ids}, "pupil": {"rays": rays}}

        faces = {f"{name}/S{n}": incidence._Face(name, None, n == 1) for name in "AB" for n in (1, 2)}
        parted = {"ray_index": 7, "end": "NOT_FOLLOWED", "end_surface_id": None, "next_surface_id": "B/S1"}
        root = path("s", None, [None, "A/S1", "A/S2", "B/S1", "B/S2"], (parted,))
        beside = path("s.0", "s", ["A/S1", "B/S1", "B/S2"], ({"ray_index": 7, "surface_ids": ["A/S1", "B/S1", "B/S2"]},))
        self.assertEqual(incidence._unfollowed(root, faces, set(), incidence._continued([beside])), set())
        monitored = path("s.0", "s", ["A/S1", "observation/m", "B/S1"],
                         ({"ray_index": 7, "surface_ids": ["A/S1", "observation/m", "B/S1", "B/S2"]},))
        self.assertEqual(incidence._unfollowed(root, faces, set(), incidence._continued([monitored])), set())
        for other in ({"ray_index": 7, "surface_ids": ["A/S1", "observation/m"]},  # only a plane after the branch point
                      {"ray_index": 7, "surface_ids": ["A/S1", "observation/m", "B/S2"]},):  # then another surface
            continued = incidence._continued([path("s.0", "s", ["A/S1", "B/S1"], (other,))])
            self.assertEqual(incidence._unfollowed(root, faces, set(), continued), {"B/S1", "B/S2"}, other)
        for other in ({"ray_index": 8, "surface_ids": ["A/S1", "B/S1"]},  # another pupil sample
                      {"ray_index": 7, "surface_ids": ["A/S1", "B/S2"]},  # not from the surface it was to meet
                      {"ray_index": 7, "surface_ids": ["A/S1"]}):  # ended at the branch point
            continued = incidence._continued([path("s.0", "s", ["A/S1", "B/S1"], (other,))])
            self.assertEqual(incidence._unfollowed(root, faces, set(), continued), {"B/S1", "B/S2"}, other)


@requires_engine
class UnitsAndConfigurations(unittest.TestCase):
    def test_members_cells_and_configurations(self) -> None:
        document = lx.compound_project()
        document["components"][0]["nominal_pose"]["position_mm"][0] = 2.0  # through a lenslet, not between two
        with TempDir() as tmp:
            unit = tmp / "unit"
            unit.mkdir()
            run_dir = run(document, unit)
            selection = select(run_dir)
            rays = json.loads((run_dir / "ray_data.json").read_text(encoding="utf-8"))
            rows = by_surface(incidence.measure(selection.parts, selection.bodies, incidence.RunRays(rays)))
            for face in ("OBJ/L1/S1", "OBJ/D2:G1/S1", "OBJ/D2:G2/S3"):
                self.assertEqual(rows[incidence.INCIDENCE, face].state, EXACT, face)
            hit = {i for p in rays["paths"] for r in p["pupil"]["rays"] for i in r["surface_ids"] if i and "/LA_" in i}
            self.assertTrue(hit)
            self.assertEqual(rows[incidence.INCIDENCE, "OBJ/LA/S1"].state, EXACT)

            variants = tmp / "variants"
            variants.mkdir()
            run_dir = run(lx.configured_project(), variants, "--configuration", "near")
            for name, expected in (("near", None), ("far", "CONFIGURATION_NOT_RUN")):
                code, _, err = invoke(dfx_tool.main, ["check", str(run_dir), "--configuration", name, "--family", "dfm",
                                                      "--select", "rule:FAB.AOI.MAX", "--out", str(tmp / name)])
                self.assertEqual(code, 0, err)
                report = json.loads((tmp / name / "dfx.json").read_text(encoding="utf-8"))
                reasons = {row["reason"] for row in report["rows"]}
                if expected is None:
                    self.assertIn("PASS", {row["outcome"] for row in report["rows"]}, reasons)
                else:
                    self.assertEqual(reasons, {expected})


if __name__ == "__main__":
    unittest.main()
