"""scripts/cad_install_smoke.py offline: what the CAD install smoke accepts from pip's install report and from the
installed commands' reports, and the order it runs them in (fake commands: no venv, no network, no CAD backend)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts import cad_install_smoke as smoke

SHA = "69cda8ae734f74335b696b0a2d64a3489adce75946e5d4627cd74f39a738765c"


def pip_item(name, version, *, requested=False, sha256=SHA):
    return {"metadata": {"name": name, "version": version}, "requested": requested,
            "download_info": {"url": f"https://files.example.invalid/{name}.whl",
                              "archive_info": {"hashes": {"sha256": sha256}}}}


def pip_report(**changes):
    items = {"os-optics-kit": pip_item("os-optics-kit", "0.6.0", requested=True, sha256="c" * 64),
             "os-optics": pip_item("os-optics", "0.15.0"),
             "cadquery-ocp-novtk": pip_item("cadquery-ocp-novtk", "8.0.1.1.0", sha256="d" * 64)}
    for name, item in changes.items():
        if item is None:
            items.pop(name.replace("_", "-"))
        else:
            items[name.replace("_", "-")] = item
    return {"version": "1", "install": list(items.values())}


def body(kind="SOLID", surfaces=("sphere", "plane"), imported=True, body_id="B1"):
    return {"body_id": body_id, "kind": kind, "surface_kinds": list(surfaces), "imported": imported}


INSPECTED = {"step_lens": {"status": "INSPECTED", "format": "STEP", "bodies": [body()]},
             "iges_part": {"status": "INSPECTED", "format": "IGES", "bodies": [body(surfaces=("plane", "cylinder"))]},
             "stl_part": {"status": "INSPECTED", "format": "STL", "bodies": [body("MESH", ())]}}
LENS = {"status": "IMPORTED", "bodies": [body()], "elements": [{"kind": "LENS"}], "probe": {"beam_id": "probe"},
        "mechanics": []}
ASSEMBLY = {**LENS, "bodies": [body(), body(surfaces=("cylinder", "plane"), body_id="B2")],
            "mechanics": [{"triangles": 480, "fused": False}]}
NO_FACET_BODIES = {"error": {"code": smoke.NO_FACET_BODIES, "message": "an Engine without facet bodies"}}
TRACED = {"outcome": {"execution": {"outcome": "COMPLETED"}}, "integrity": {"consistent": True},
          "observations": [{"observation_id": "image", "arrival_count": 64}]}


class FakeEnvironment(smoke.Environment):
    """The venv's commands replaced by canned results: each writes the report its arguments name."""

    def __init__(self, out: Path, *, exits=None, reports=None, refusals=None):
        self.out, self.count, self.failures, self.calls = out, 0, [], []
        self.exits = exits or {}
        self.refusals = refusals or {}
        self.reports = {"install": pip_report(), **{f"inspect-{role}": doc for role, doc in INSPECTED.items()},
                        "import-step_lens": LENS, "import-assembly": ASSEMBLY, **(reports or {})}

    def run(self, step, command, *args, cwd=None, env=None, refusal=None):
        self.count += 1
        self.calls.append((step, command, args, cwd, env))
        if step in self.refusals:
            refused = self.refusals[step]
            self.check(step, [] if refused["error"]["code"] == refusal else ["exit 4"])
            return 4, refused
        if "--report" in args and step in self.reports:
            Path(args[args.index("--report") + 1]).write_text(json.dumps(self.reports[step]), encoding="utf-8")
        code = self.exits.get(step, 0)
        self.check(step, [f"exit {code}"] if code else [])
        return code, TRACED if step.startswith("summary-") else {}


class SmokeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.wheel = self.out / "os_optics_kit-0.6.0-py3-none-any.whl"
        self.files = {role: self.out / name for role, name in smoke.FIXTURES.items()}

    def run_smoke(self, environment, **selection):
        summary = smoke.smoke(environment, self.wheel, self.files, **selection)
        return summary, [step for step, *_ in environment.calls]

    def test_a_complete_run_installs_imports_traces_and_tests_in_order(self):
        environment = FakeEnvironment(self.out)
        summary, steps = self.run_smoke(environment, engine_version="0.15.0", engine_sha256=SHA)
        self.assertEqual(environment.failures, [])
        # install and pip check first, every fixture inspected, each import traced and read back, the tests last
        self.assertEqual((steps[:2], steps[-1]), (["install", "pip-check"], "tests"))
        self.assertLessEqual({f"inspect-{role}" for role in ("step_lens", "iges_part", "stl_part")}, set(steps))
        for role in ("step_lens", "assembly"):
            self.assertLess(steps.index(f"import-{role}"), steps.index(f"run-{role}"))
            self.assertEqual(steps.index(f"run-{role}") + 1, steps.index(f"summary-{role}"))
        self.assertEqual(summary["installed"], {"os-optics-kit": "0.6.0", "os-optics": "0.15.0",
                                                "cadquery-ocp-novtk": "8.0.1.1.0"})
        # the Kit wheel is the one requirement; the Engine only a constraint, exactly the selected release
        install = environment.calls[0][2]
        self.assertEqual(install[-1], str(self.wheel))
        self.assertEqual(Path(install[install.index("--constraint") + 1]).read_text("utf-8"), "os-optics==0.15.0\n")
        # the CAD tests of this checkout run against the installed wheel, with a missing backend a failure
        _step, _command, args, cwd, env = environment.calls[-1]
        self.assertEqual(cwd, smoke.ROOT)
        self.assertEqual(env, {"OS_OPTICS_KIT_REQUIRE_CAD": "1"})
        self.assertIn("tests/test_cad_install_smoke.py", args)
        self.assertEqual(summary["tests"], [arg for arg in args if arg.startswith("tests/")])
        # every import names the material the smoke wrote (no catalog is read)
        for _step, _command, args, _cwd, _env in environment.calls[5:]:
            if args[:2] == ("cad", "import"):
                material = json.loads(Path(args[args.index("--material") + 1]).read_text("utf-8"))
                self.assertEqual(material["material_id"], smoke.MATERIAL["material_id"])

    def test_an_engine_without_facet_bodies_refuses_only_the_lens_in_its_mount(self):
        environment = FakeEnvironment(self.out, refusals={"import-assembly": NO_FACET_BODIES})
        summary, steps = self.run_smoke(environment)
        self.assertEqual(environment.failures, [])
        self.assertEqual(summary["assembly"], smoke.NO_FACET_BODIES)
        self.assertIn("run-step_lens", steps)
        self.assertNotIn("run-assembly", steps)
        # the same refusal of the single lens is a failure
        environment = FakeEnvironment(self.out, refusals={"import-step_lens": NO_FACET_BODIES})
        self.run_smoke(environment)
        self.assertEqual([failure["step"] for failure in environment.failures], ["import-step_lens"])

    def test_a_failed_install_runs_nothing_else(self):
        environment = FakeEnvironment(self.out, exits={"install": 1})
        _, steps = self.run_smoke(environment)
        self.assertEqual(steps, ["install"])
        self.assertEqual([failure["step"] for failure in environment.failures], ["install"])

    def test_an_import_that_fails_or_is_incomplete_is_not_traced(self):
        incomplete = {**ASSEMBLY, "status": "INCOMPLETE", "bodies": [body(), body(imported=False, body_id="B2")]}
        environment = FakeEnvironment(self.out, exits={"import-step_lens": 4}, reports={"import-assembly": incomplete})
        _, steps = self.run_smoke(environment)
        self.assertNotIn("run-step_lens", steps)
        self.assertNotIn("run-assembly", steps)
        self.assertIn("tests", steps)  # the tests still run and report their own failures
        problems = [failure["problem"] for failure in environment.failures if failure["step"] == "import-assembly"]
        self.assertTrue(any("B2" in problem for problem in problems), problems)

    def test_a_backend_installed_by_request_fails(self):
        environment = FakeEnvironment(self.out, reports={"install": pip_report(
            cadquery_ocp_novtk=pip_item("cadquery-ocp-novtk", "8.0.1.1.0", requested=True))})
        self.run_smoke(environment)
        self.assertEqual([failure["step"] for failure in environment.failures], ["install"])


class InstallReportTests(unittest.TestCase):
    def problems(self, report, **selection):
        selection = {"engine_wheel": None, "engine_version": None, "engine_sha256": None, **selection}
        return smoke.install_problems(report, **selection)

    def test_the_kit_requested_and_its_dependencies_through_its_metadata_pass(self):
        versions, problems = self.problems(pip_report(), engine_version="0.15.0", engine_sha256=SHA)
        self.assertEqual(problems, [])
        self.assertEqual(versions["cadquery-ocp-novtk"], "8.0.1.1.0")

    def test_a_missing_backend_fails(self):
        # a platform outside the dependency's marker, or a wheel whose metadata lost it
        _, problems = self.problems(pip_report(cadquery_ocp_novtk=None))
        self.assertEqual(len(problems), 1)
        self.assertIn("cadquery-ocp-novtk", problems[0])

    def test_a_requested_engine_or_an_unrequested_kit_fails(self):
        _, problems = self.problems(pip_report(os_optics=pip_item("os-optics", "0.15.0", requested=True)))
        self.assertEqual(len(problems), 1)
        _, problems = self.problems(pip_report(os_optics_kit=pip_item("os-optics-kit", "0.6.0")))
        self.assertEqual(len(problems), 1)

    def test_another_engine_than_the_selected_one_fails(self):
        _, problems = self.problems(pip_report(os_optics=pip_item("os-optics", "0.15.1", sha256="b" * 64)),
                                    engine_version="0.15.0", engine_sha256=SHA)
        self.assertEqual(len(problems), 2)  # another version and another artifact

    def test_the_candidate_wheel_is_compared_by_its_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            wheel = Path(directory) / "os_optics-0.16.0.dev0-py3-none-any.whl"
            wheel.write_bytes(b"candidate")
            digest = hashlib.sha256(b"candidate").hexdigest()
            candidate = pip_report(os_optics=pip_item("os-optics", "0.16.0.dev0", sha256=digest))
            self.assertEqual(self.problems(candidate, engine_wheel=wheel)[1], [])
            self.assertEqual(len(self.problems(pip_report(), engine_wheel=wheel)[1]), 1)


class ReportFactTests(unittest.TestCase):
    def test_each_reading_has_its_format_body_kind_and_surface(self):
        self.assertEqual(smoke.inspect_problems(INSPECTED["step_lens"], "STEP", "SOLID", "sphere"), [])
        self.assertEqual(smoke.inspect_problems(INSPECTED["stl_part"], "STL", "MESH"), [])
        # a lens read without its analytic faces (a mesh), an open shell, a refused reading
        meshed = {**INSPECTED["step_lens"], "bodies": [body(surfaces=("other",))]}
        self.assertEqual(len(smoke.inspect_problems(meshed, "STEP", "SOLID", "sphere")), 1)
        shell = {**INSPECTED["iges_part"], "bodies": [body("OPEN_SHELL")]}
        self.assertEqual(len(smoke.inspect_problems(shell, "IGES", "SOLID")), 1)
        self.assertEqual(len(smoke.inspect_problems({}, "STL", "MESH")), 3)

    def test_an_import_needs_every_body_a_lens_a_probe_and_for_a_mount_its_facets(self):
        self.assertEqual(smoke.import_problems(LENS, mechanics=False), [])
        self.assertEqual(smoke.import_problems(ASSEMBLY, mechanics=True), [])
        self.assertEqual(len(smoke.import_problems(LENS, mechanics=True)), 1)
        self.assertEqual(len(smoke.import_problems({**LENS, "elements": [{"kind": "WINDOW"}]}, mechanics=False)), 1)
        self.assertEqual(len(smoke.import_problems({**LENS, "probe": None}, mechanics=False)), 1)

    def test_a_trace_needs_a_completed_consistent_run_with_arrivals(self):
        self.assertEqual(smoke.trace_problems(TRACED), [])
        dark = {**TRACED, "observations": [{"observation_id": "image", "arrival_count": 0}]}
        self.assertEqual(len(smoke.trace_problems(dark)), 1)
        self.assertEqual(len(smoke.trace_problems({})), 3)


class FixtureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_the_manifest_renames_a_role(self):
        for name in smoke.FIXTURES.values():
            (self.root / name).touch()
        (self.root / "doublet.stp").touch()
        self.assertEqual(smoke.fixtures(self.root)["step_lens"].name, smoke.FIXTURES["step_lens"])
        (self.root / "fixtures.json").write_text(json.dumps({"install_smoke": {"step_lens": "doublet.stp"}}),
                                                 encoding="utf-8")
        files = smoke.fixtures(self.root)
        self.assertEqual(files["step_lens"], self.root / "doublet.stp")
        self.assertEqual(files["assembly"].name, smoke.FIXTURES["assembly"])

    def test_a_missing_fixture_is_refused(self):
        with self.assertRaises(smoke.Refused) as refused:
            smoke.fixtures(self.root)
        self.assertEqual(refused.exception.code, "FIXTURE_MISSING")
        self.assertEqual(set(refused.exception.details["fixtures"]), set(smoke.FIXTURES))


class ArgumentTests(unittest.TestCase):
    def main(self, *argv):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                code = smoke.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, stderr.getvalue()

    def test_a_digest_without_a_selection_is_a_usage_error(self):
        code, message = self.main("--dist", "dist", "--out", "out", "--engine-sha256", SHA)
        self.assertEqual(code, 2)
        self.assertIn("--engine-version or --engine-wheel", message)

    def test_an_existing_output_and_a_dist_without_one_wheel_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, message = self.main("--dist", str(root), "--out", str(root))
            self.assertEqual((code, json.loads(message)["error"]["code"]), (4, "OUTPUT_EXISTS"))
            for name in ("os_optics_kit-0.6.0-py3-none-any.whl", "os_optics_kit-0.7.0-py3-none-any.whl"):
                (root / name).touch()
            code, message = self.main("--dist", str(root), "--out", str(root / "out"))
            self.assertEqual((code, json.loads(message)["error"]["code"]), (4, "WHEEL_NOT_ONE"))
            self.assertFalse((root / "out").exists())


if __name__ == "__main__":
    unittest.main()
