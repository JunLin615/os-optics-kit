"""The CI engine gate: which engine CI tests, present/missing from an exact dry-run resolution, the installed engine
in the job summary, the version the alignment runner installs, and which baseline changes move the verified
baseline."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import check_alignment, engine_gate

ROOT = Path(__file__).resolve().parents[1]
WHEEL = "os_optics-0.14.0-py3-none-any.whl"
SHA = "fc1b5dc31ee29488da666f785d81ff08409bbdceddb2a5c98cae8707f07bf069"
OTHER_SHA = "58f78421186dc655e043f31f9fabeae1b1c17f703d6a84ed0d3a37b443960084"


def baseline(verified="0.14.0", candidate=None, requirement=">=0.14,<0.15"):
    engine = {"distribution": "os-optics", "requirement": requirement, "verified_version": verified}
    if candidate is not None:
        engine["candidate_version"] = candidate
    return {"schema": "os-optics-kit.baseline", "schema_version": 1, "kit_version": "0.5.0", "engine": engine,
            "catalog": {"version": "2026-10-28.1", "schema_version": "3.2", "sha256": "a" * 64},
            "python": ["3.11", "3.14"]}


def fake_pip(version=None, *, returncode=0, stderr="", name="os-optics", sha256=SHA, calls=None):
    """A stand-in for subprocess.run that writes a pip --report file, as pip --dry-run does."""

    def run(cmd, **_kwargs):
        if calls is not None:
            calls.append(cmd[-1])
        report = Path(cmd[cmd.index("--report") + 1])
        if version is not None:
            url = f"https://files.pythonhosted.org/packages/aa/bb/os_optics-{version}-py3-none-any.whl"
            report.write_text(json.dumps({"version": "1", "install": [{
                "metadata": {"name": name, "version": version},
                "download_info": {"url": url, "archive_info": {"hashes": {"sha256": sha256}}}}]}),
                encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, "", stderr)

    return run


class EngineUnderTestTests(unittest.TestCase):
    def test_the_candidate_is_tested_while_one_is_set(self):
        # PR #42: verified 0.13.0, candidate 0.14.0 -> the job tests 0.14.0, not the previous verified engine
        selected = engine_gate.engine_under_test(baseline("0.13.0", "0.14.0"))
        self.assertEqual((selected["version"], selected["role"], selected["spec"]),
                         ("0.14.0", "candidate", "os-optics==0.14.0"))

    def test_the_verified_engine_is_tested_after_the_baseline_moves(self):
        selected = engine_gate.engine_under_test(baseline("0.14.0"))
        self.assertEqual((selected["version"], selected["role"], selected["spec"]),
                         ("0.14.0", "verified", "os-optics==0.14.0"))

    def test_an_exact_pin_never_a_range(self):
        # the range would install the newest 0.14.x, which is not the engine the cases were verified with
        self.assertEqual(engine_gate.engine_under_test(baseline("0.14.0"))["spec"], "os-optics==0.14.0")
        self.assertEqual(engine_gate.engine_under_test(baseline("0.14.0", "0.14.2"))["spec"], "os-optics==0.14.2")

    def test_an_engine_outside_the_requirement_is_an_error(self):
        # the kit refuses it (ENGINE_UNSUPPORTED): installing it can only produce the failure of run 45676235040
        for document in (baseline("0.13.0"), baseline("0.13.0", "0.15.0")):
            with self.subTest(engine=document["engine"]), self.assertRaisesRegex(ValueError, "outside"):
                engine_gate.engine_under_test(document)

    def test_malformed_versions_are_errors(self):
        for document in (baseline("latest"), baseline("0.14.0", "v0.14.0"), baseline("0.14.0", "--index-url=x"),
                         {"engine": "0.14.0"}):
            with self.subTest(document=document), self.assertRaises(ValueError):
                engine_gate.engine_under_test(document)

    def test_requirement_comes_from_the_baseline(self):
        engine = json.loads((ROOT / "baseline.json").read_text(encoding="utf-8"))["engine"]
        version = engine.get("candidate_version") or engine["verified_version"]
        self.assertEqual(engine_gate.requirement(), f"os-optics=={version}")


class ResolveTests(unittest.TestCase):
    def test_resolved_version_and_artifact(self):
        found = engine_gate.resolve("os-optics==0.14.0", fake_pip("0.14.0"))
        self.assertEqual(found, {"version": "0.14.0", "sha256": SHA, "filename": WHEEL,
                                 "url": f"https://files.pythonhosted.org/packages/aa/bb/{WHEEL}"})
        # pip may exit non-zero after writing the report; the report decides
        self.assertEqual(engine_gate.resolve("os-optics==0.14.2", fake_pip("0.14.2", returncode=1))["version"],
                         "0.14.2")
        # an exact pin (==) names the distribution; the name is normalized as pip normalizes it
        self.assertEqual(engine_gate.resolve("os-optics==0.14.0", fake_pip("0.14.0", name="os_optics"))["version"],
                         "0.14.0")

    def test_unresolvable_version_is_missing(self):
        run = fake_pip(None, returncode=1, stderr="ERROR: No matching distribution found for os-optics==0.15.0")
        self.assertIsNone(engine_gate.resolve("os-optics==0.15.0", run))

    def test_other_pip_failures_are_errors_not_skips(self):
        with self.assertRaises(RuntimeError):
            engine_gate.resolve("os-optics==0.14.0", fake_pip(None, returncode=2, stderr="network unreachable"))


class GateMainTests(unittest.TestCase):
    def run_main(self, document, pip, base=None):
        """Run the gate on ``document``; with ``base`` (the base revision's baseline.json), as CI runs it."""
        with tempfile.TemporaryDirectory() as tmp:
            output, summary = Path(tmp) / "out", Path(tmp) / "summary"
            out, err = io.StringIO(), io.StringIO()
            original = engine_gate.read_baseline, engine_gate.resolve, engine_gate._show
            original_resolve = original[1]
            engine_gate.read_baseline = lambda root=None: document
            engine_gate.resolve = lambda spec: original_resolve(spec, pip)
            engine_gate._show = lambda ref: base
            arguments = ["--github-output", str(output), "--summary", str(summary)]
            if base is not None:
                arguments += ["--integration-base", "BASE"]
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = engine_gate.main(arguments)
            finally:
                engine_gate.read_baseline, engine_gate.resolve, engine_gate._show = original
            outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()) \
                if output.exists() else {}
            return (code, outputs, summary.read_text(encoding="utf-8") if summary.exists() else "", err.getvalue(),
                    out.getvalue())

    def test_present_writes_the_exact_version_and_artifact(self):
        calls = []
        code, outputs, summary, err, _ = self.run_main(baseline("0.13.0", "0.14.0"), fake_pip("0.14.0", calls=calls))
        self.assertEqual(code, 0)
        self.assertEqual(calls, ["os-optics==0.14.0"])
        self.assertEqual(outputs, {"engine_candidate": "present", "version": "0.14.0", "role": "candidate",
                                   "filename": WHEEL, "sha256": SHA})
        self.assertNotIn(engine_gate.MARKER, err + summary)
        self.assertIn("### Engine under test: os-optics 0.14.0", summary)
        self.assertIn(SHA, summary)
        self.assertIn("engine.verified_version is 0.13.0", summary)

    def test_missing_writes_the_marker_and_exits_zero(self):
        run = fake_pip(None, returncode=1, stderr="ERROR: No matching distribution found for os-optics==0.14.1")
        code, outputs, summary, err, _ = self.run_main(baseline("0.14.1"), run)
        self.assertEqual(code, 0)
        self.assertEqual((outputs["engine_candidate"], outputs["version"], outputs["sha256"]),
                         ("missing", "0.14.1", ""))
        self.assertIn(engine_gate.MARKER, err)
        self.assertIn(engine_gate.MARKER, summary)

    def test_a_baseline_change_pins_the_published_release_by_its_sha256(self):
        # #59: the published release every Engine job installs is pinned by the digest the gate resolved
        code, outputs, _, _, _ = self.run_main(baseline("0.14.0"), fake_pip("0.14.0"), base=baseline("0.13.0"))
        self.assertEqual(code, 0)
        self.assertEqual((outputs["source"], outputs["engine_candidate"], outputs["sha256"]), ("pypi", "present", SHA))
        # an index that lists the release without a SHA-256 fails the gate instead of selecting it by version only
        code, outputs, _, _, out = self.run_main(baseline("0.14.0"), fake_pip("0.14.0", sha256=None),
                                                 base=baseline("0.13.0"))
        self.assertEqual(code, 1)
        self.assertNotIn("engine_candidate", outputs)
        self.assertIn(engine_gate.NO_SHA256, json.loads(out)["error"])
        # an ordinary change tests Engine main and resolves nothing; a local check still reports the version alone
        self.assertEqual(self.run_main(baseline("0.14.0"), fake_pip("0.14.0", sha256=None),
                                       base=baseline("0.14.0"))[:2], (0, {"source": "main"}))
        code, outputs, _, _, _ = self.run_main(baseline("0.14.0"), fake_pip("0.14.0", sha256=None))
        self.assertEqual((code, outputs["engine_candidate"], outputs["sha256"]), (0, "present", ""))

    def test_a_resolution_to_another_version_or_an_inconsistent_baseline_fails_the_gate(self):
        for document, pip in ((baseline("0.14.0"), fake_pip("0.14.3")), (baseline("0.13.0"), fake_pip("0.13.0"))):
            with self.subTest(engine=document["engine"]):
                code, outputs, _, _, out = self.run_main(document, pip)
                self.assertEqual(code, 1)
                self.assertEqual(outputs, {})
                self.assertEqual(json.loads(out)["status"], "ERROR")


class InstalledTests(unittest.TestCase):
    def report(self, version, sha256=SHA, verified=True):
        return {"installed_version": version,
                "engine_source": {"mode": "pypi", "publication_verified": verified, "sha256": sha256,
                                  "filename": f"os_optics-{version}-py3-none-any.whl",
                                  "url": f"https://files.pythonhosted.org/packages/x/os_optics-{version}.whl"}}

    def run_installed(self, report, *arguments):
        with tempfile.TemporaryDirectory() as tmp:
            path, summary = Path(tmp) / "report.json", Path(tmp) / "summary"
            if report is not None:
                path.write_text(json.dumps(report), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = engine_gate.main(["--summary", str(summary), "installed", str(path), *arguments])
            return code, summary.read_text(encoding="utf-8"), out.getvalue()

    def test_the_selected_engine_is_shown_with_its_wheel_hash(self):
        code, summary, _ = self.run_installed(self.report("0.14.0"), "--expect", "0.14.0", "--expect-sha256", SHA)
        self.assertEqual(code, 0)
        self.assertIn("### Engine installed: os-optics 0.14.0", summary)
        self.assertIn(f"| SHA-256 | {SHA} |", summary)
        self.assertIn(f"| Wheel | {WHEEL} |", summary)
        self.assertNotIn(engine_gate.MISMATCH, summary)

    def test_the_run_45676235040_environment_fails(self):
        # the gate selected 0.14.0, the alignment runner installed the previous verified engine 0.13.0
        code, summary, out = self.run_installed(self.report("0.13.0", OTHER_SHA), "--expect", "0.14.0",
                                                "--expect-sha256", SHA)
        self.assertEqual(code, 1)
        self.assertIn(engine_gate.MISMATCH, summary)
        self.assertIn("installed os-optics 0.13.0, the gate selected 0.14.0", out)
        self.assertIn(f"::error title={engine_gate.MISMATCH}::", out)

    def test_another_artifact_no_pypi_evidence_or_no_report_fails(self):
        for report, expect_sha in ((self.report("0.14.0", OTHER_SHA), SHA), (self.report("0.14.0", verified=False), ""),
                                   (None, SHA), ({"installed_version": None}, SHA)):
            with self.subTest(report=report):
                code, summary, _ = self.run_installed(report, "--expect", "0.14.0", "--expect-sha256", expect_sha)
                self.assertEqual(code, 1)
                self.assertIn(engine_gate.MISMATCH, summary)


    def test_a_pin_without_a_digest_fails_and_a_version_only_check_still_passes(self):
        # #59: the Engine jobs pass the selected digest; an empty one is a pin with nothing to compare, not a pass
        code, summary, out = self.run_installed(self.report("0.14.0"), "--expect", "0.14.0", "--expect-sha256", "")
        self.assertEqual(code, 1)
        self.assertIn(engine_gate.NO_SHA256, summary)
        self.assertIn(f"::error title={engine_gate.MISMATCH}::{engine_gate.NO_SHA256}", out)
        # without --expect-sha256 the check compares the version and the PyPI evidence only
        code, summary, _ = self.run_installed(self.report("0.14.0", OTHER_SHA), "--expect", "0.14.0")
        self.assertEqual(code, 0)
        self.assertNotIn(engine_gate.MISMATCH, summary)

    def test_the_kit_wheel_built_for_the_engine_must_be_installed(self):
        selection = ["--expect", "0.15.0", "--expect-sha256", SHA, "--expect-kit-sha256"]
        report = {**self.report("0.15.0", verified=False), "kit_source": {"mode": "wheel", "sha256": OTHER_SHA}}
        report["engine_source"]["mode"] = "local-wheel"
        code, summary, _ = self.run_installed(report, *selection, OTHER_SHA)
        self.assertEqual(code, 0)
        self.assertIn(f"| Kit wheel SHA-256 | {OTHER_SHA} |", summary)
        from_checkout = {**report, "kit_source": {"mode": "source"}}
        for installed, digest in ((report, SHA), (report, ""), (from_checkout, OTHER_SHA)):
            with self.subTest(digest=digest, kit=installed["kit_source"]):
                code, _, out = self.run_installed(installed, *selection, digest)
                self.assertEqual(code, 1)
                self.assertIn("installed Kit wheel SHA-256", out)


class BaselineMovesTests(unittest.TestCase):
    def test_moves(self):
        self.assertEqual(engine_gate.baseline_moves(baseline("0.13.0"), baseline("0.13.0")), [])
        # naming a candidate does not move the verified baseline
        self.assertEqual(engine_gate.baseline_moves(baseline("0.13.0"), baseline("0.13.0", "0.14.0")), [])
        self.assertEqual(engine_gate.baseline_moves(baseline("0.13.0", "0.14.0"), baseline("0.14.0")),
                         ["engine.verified_version"])
        moved = baseline("0.13.0")
        moved["catalog"]["version"] = "2026-11-24.1"
        self.assertEqual(engine_gate.baseline_moves(baseline("0.13.0"), moved), ["catalog"])


class GateVersionInstallTests(unittest.TestCase):
    """Run 45676235040: the gate said 0.14.0, the alignment runner installed baseline's verified 0.13.0."""

    def test_the_alignment_runner_installs_exactly_the_gate_version(self):
        document = baseline("0.13.0", "0.14.0")
        gate_version = engine_gate.engine_under_test(document)["version"]
        self.assertEqual(gate_version, "0.14.0")
        with tempfile.TemporaryDirectory() as tmp:
            for requested, expected in ((gate_version, "0.14.0"), ("baseline", gate_version), ("0.13.0", "0.13.0")):
                with self.subTest(requested=requested):
                    runner = check_alignment.AlignmentCheck(ROOT, Path(tmp) / requested, requested)
                    self.assertTrue(runner._artifacts(document))
                    self.assertEqual(runner.target, expected)
                    self.assertEqual(runner._engine_requirement(), f"os-optics[protected]=={expected}")


if __name__ == "__main__":
    unittest.main()
