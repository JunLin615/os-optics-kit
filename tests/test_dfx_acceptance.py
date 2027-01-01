"""Acceptance of ``os-optics-kit dfx`` (#81) end to end through ``os_optics_kit.cli.main`` and the installed Engine
CLI: inputs (Project, saved run, assembly plan) stay byte-identical and the run stays CURRENT; nothing else in the kit
imports the checker; every entry point of the command with its exit codes; the bundled example (DFM passes while DFT
cannot verify the form requirement); the bundled profile's evidence; a user override through the table form; and an
unsupported element never reported as PASS."""

from __future__ import annotations

import ast
import csv
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from tests import dfx_fixtures_core as fx
from tests import dfx_fixtures_dfa as fa
from tests import lens_export_fixtures as lx
from tests.workflow_fixtures import ROOT, TempDir, catalog_available, invoke, requires_engine

from os_optics_kit import cli

PACKAGE = ROOT / "tools" / "os_optics_kit"
EXAMPLES = ROOT / "docs" / "examples" / "dfx"
BUNDLED = PACKAGE / "dfx" / "data" / "public-screening.json"
NOTICE = "not supplier approved"
#: the bundled limit row a user override edits (clear aperture to diameter ratio of polished surfaces)
RATIO_RULE, RATIO_LIMIT = "FAB.CA.RATIO.MAX", "FAB.CA.RATIO.MAX.POLISHED"


def dfx(*argv: str | Path) -> tuple[int, dict | None, str]:
    """``os-optics-kit dfx ARGV`` through the kit's command dispatcher."""

    return invoke(cli.main, ["dfx", *map(str, argv)])


def error_code(stderr: str) -> str:
    return json.loads(stderr.strip().splitlines()[-1])["error"]["code"]


def engine(*argv: str | Path) -> subprocess.CompletedProcess:
    """The installed Engine's own command line (``os-optics ARGV``)."""

    return subprocess.run([sys.executable, "-m", "os_optics", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", timeout=600)


def read_report(directory: Path) -> dict:
    return json.loads((directory / "dfx.json").read_text(encoding="utf-8"))


def tree(*roots: Path) -> dict[str, str]:
    """Every file under ``roots`` (or the file itself) -> its SHA-256: equal exactly when nothing was added, removed
    or changed."""

    files: dict[str, str] = {}
    for root in roots:
        for path in sorted([root] if root.is_file() else root.rglob("*")):
            if path.is_file():
                files[path.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def rows_of(report: dict, family: str | None = None, rule_id: str | None = None) -> list[dict]:
    return [row for row in report["rows"] if (family is None or row["family"] == family)
            and (rule_id is None or row["rule_id"] == rule_id)]


def row_for(report: dict, rule_id: str, subject_id: str) -> dict:
    found = [row for row in rows_of(report, rule_id=rule_id) if row["subject"]["id"] == subject_id]
    assert len(found) == 1, (rule_id, subject_id, found)
    return found[0]


def rule_pack(value: str = "0.85", policy: str = "HARD") -> dict:
    """A user rule pack: the polished clear-aperture ratio limit replaced (same id and scope as the bundled row)."""

    bundled = json.loads(BUNDLED.read_text(encoding="utf-8"))
    limit = dict(fx.by_id(bundled["limits"], "limit_id", RATIO_LIMIT))
    limit.update(value=value, policy=policy, basis="USER_DEFINED", source_refs=["U-PACK"])
    limit.pop("note", None)
    return {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY", "profile_id": "my-pack",
            "profile_version": "7", "status": "USER_DEFINED",
            "sources": [{"source_id": "U-PACK", "title": "Shop clear-aperture rule", "evidence_type": "USER_DECLARATION"}],
            "limits": [limit]}


def edit_table(path: Path, key: str, changes: dict[str, str], key_column: str) -> None:
    """Edit one row of an exported table in its own form (BOM, ``\\n`` line ends, RFC 4180 quoting)."""

    text = path.read_bytes().decode("utf-8-sig")
    records = list(csv.reader(io.StringIO(text, newline="")))
    header = records[0]
    hits = [record for record in records[1:] if record[header.index(key_column)] == key]
    assert len(hits) == 1, (path.name, key)
    for column, value in changes.items():
        hits[0][header.index(column)] = value
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(records)
    path.write_bytes(("﻿" + buffer.getvalue()).encode("utf-8"))


# --------------------------------------------------------------------------------------------- without the Engine

class WorkflowIntegrity(unittest.TestCase):
    """The checker is opt-in: only its own command reaches it, and the other commands work as before."""

    @staticmethod
    def checker_imports(path: Path) -> list[str]:
        """The imports in ``path`` that resolve to ``os_optics_kit.dfx`` (absolute or relative, any level)."""

        module = ".".join(("os_optics_kit", *path.relative_to(PACKAGE).with_suffix("").parts))
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        package = package.removesuffix(".__init__")
        found = []
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".")
                    parts = parts[:len(parts) - node.level + 1]
                    base = ".".join([*parts, base] if base else parts)
                names = [base] + [f"{base}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = [node.value] if node.value.startswith("os_optics_kit.dfx") else []
            found += [name for name in names if name == "os_optics_kit.dfx" or name.startswith("os_optics_kit.dfx.")]
        return found

    def test_only_explicit_dfx_consumers_import_the_checker(self) -> None:
        allowed = {PACKAGE / "dfx_tool.py", PACKAGE / "cli.py"}
        offenders = {}
        for path in sorted(PACKAGE.rglob("*.py")):
            if path in allowed or (PACKAGE / "dfx") in path.parents:
                continue
            if hits := self.checker_imports(path):
                offenders[path.relative_to(ROOT).as_posix()] = hits
        # 'export manufacturing' reads the requirements file with the requirements reader, and nothing else of dfx
        self.assertEqual(sorted(set(offenders.pop("tools/os_optics_kit/export_manufacturing.py", []))),
                         ["os_optics_kit.dfx", "os_optics_kit.dfx.requirements"])
        # 'cad spec --from' reads a requirements file with the same reader
        self.assertEqual(sorted(set(offenders.pop("tools/os_optics_kit/cad/part_ids.py", []))),
                         ["os_optics_kit.dfx", "os_optics_kit.dfx.requirements"])
        # An explicit route policy may evaluate the referenced limits. A locked trial may check assembly.
        # Keep the exact dependencies here so an unconditional import in an unrelated command is still caught.
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/constraint_policy.py", [])), {
            "os_optics_kit.dfx", "os_optics_kit.dfx.evaluate", "os_optics_kit.dfx.metrics",
            "os_optics_kit.dfx.profile", "os_optics_kit.dfx.command", "os_optics_kit.dfx.command.collect",
            "os_optics_kit.dfx.inputs", "os_optics_kit.dfx.inputs.Inputs",
        })
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/study/locked_focus.py", [])), {
            "os_optics_kit.dfx.assembly", "os_optics_kit.dfx.assembly.validate_assembly",
            "os_optics_kit.dfx.assembly.check_pose",
        })
        # Imaging requests reuse only the continuous radial section bounds at inspection time.
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/study/imaging/geometry.py", [])), {
            "os_optics_kit.dfx", "os_optics_kit.dfx.sections",
        })
        # 'barrel' names the Project it was derived from; 'export compare' measures the lenses with the same helpers.
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/barrel/derive.py", [])), {
            "os_optics_kit.dfx.dfa", "os_optics_kit.dfx.dfa.project_hash",
        })
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/export_compare.py", [])), {
            "os_optics_kit.dfx", "os_optics_kit.dfx.air_gaps", "os_optics_kit.dfx.surface_metrics",
            "os_optics_kit.dfx.thickness",
        })
        # A tolerance spec with 'dfx_assumptions' checks each row with the DFX row validator, only when it has them.
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/study/tolerance_inputs.py", [])), {
            "os_optics_kit.dfx.tolerance", "os_optics_kit.dfx.tolerance.validate_row",
        })
        # The optimizer measures the walls and air gaps of the candidates it promotes, never at a search step.
        self.assertEqual(set(offenders.pop("tools/os_optics_kit/optimize.py", [])), {
            "os_optics_kit.dfx", "os_optics_kit.dfx.clearance", "os_optics_kit.dfx.evaluate",
        })
        self.assertEqual(offenders, {})
        self.assertTrue(self.checker_imports(PACKAGE / "dfx_tool.py"))  # the scan sees the command's own imports

    def test_other_commands_dispatch_without_loading_the_checker(self) -> None:
        script = ("import contextlib, io, json, sys\n"
                  "from os_optics_kit import cli\n"
                  "codes = {}\n"
                  "for name in cli.COMMANDS:\n"
                  "    if name == 'dfx':\n"
                  "        continue\n"
                  "    out = io.StringIO()\n"
                  "    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):\n"
                  "        codes[name] = [cli.main([name, '--help']), 'usage' in out.getvalue()]\n"
                  "loaded = sorted(m for m in sys.modules if m.startswith('os_optics_kit.dfx'))\n"
                  "print(json.dumps({'codes': codes, 'loaded': loaded}))\n")
        result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True,
                                timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(outcome["codes"])
        self.assertEqual({name: value for name, value in outcome["codes"].items() if value != [0, True]}, {})
        self.assertEqual(outcome["loaded"], [])


class BundledProfileEvidence(unittest.TestCase):
    """The bundled public-screening profile is a screening of cited public data, never a supplier's statement."""

    def setUp(self) -> None:
        self.profile = json.loads(BUNDLED.read_text(encoding="utf-8"))

    def test_basis_assumptions_and_uncertainty(self) -> None:
        self.assertEqual(self.profile["status"], "PUBLIC_SCREENING")
        self.assertIn(NOTICE, self.profile["statement"])
        self.assertEqual([lim["limit_id"] for lim in self.profile["limits"]
                          if lim["basis"] in ("SUPPLIER_STATED", "USER_DEFINED")], [])
        self.assertEqual([m["method_id"] for m in self.profile["methods"] if "expanded_uncertainty" in m], [])
        self.assertEqual([lim["limit_id"] for lim in self.profile["limits"] if lim["basis"] == "DERIVED_SCREENING"
                          and not str(lim.get("assumption") or "").strip()], [])

    def test_forbes_is_a_secondary_slope_reference_only(self) -> None:
        rows = [row for row in self.profile["limits"] if "S-FORBES-2011" in row["source_refs"]]
        self.assertEqual([row["limit_id"] for row in rows], ["FAB.DEPART_SLOPE.MAX.SUBAPERTURE"])
        slope = rows[0]
        self.assertIn("S-KUMLER-2005", slope["source_refs"])
        self.assertEqual((slope["value"], slope["unit"], slope["policy"], slope["basis"]),
                         ("2", "um/mm", "ADVISORY", "DERIVED_SCREENING"))

    def test_every_cited_source_has_a_url_and_evidence_type(self) -> None:
        sources = {source["source_id"]: source for source in self.profile["sources"]}
        cited = {ref for entry in self.profile["limits"] + self.profile["methods"] + self.profile["processes"]
                 for ref in entry.get("source_refs", [])}
        self.assertEqual(cited - set(sources), set())
        for ref in sorted(cited):
            self.assertTrue(sources[ref].get("url") and sources[ref].get("evidence_type"), ref)


class RulesCommands(unittest.TestCase):
    """``dfx rules list | show | validate`` on the bundled profile and a user rule pack."""

    def test_list_show_validate(self) -> None:
        bundled = json.loads(BUNDLED.read_text(encoding="utf-8"))
        code, out, err = dfx("rules", "list")
        self.assertEqual(code, 0, err)
        assert out is not None
        self.assertEqual(out["profile"]["id"], "public-screening")
        self.assertEqual({r["rule_id"] for r in out["rules"]}, {r["rule_id"] for r in bundled["rules"]})
        code, out, err = dfx("rules", "list", "--family", "dfm")
        assert out is not None
        self.assertEqual({r["family"] for r in out["rules"]}, {"DFM"})
        code, out, err = dfx("rules", "show", RATIO_RULE)
        self.assertEqual(code, 0, err)
        assert out is not None
        limit = fx.by_id(out["rule"]["limits"], "limit_id", RATIO_LIMIT)
        self.assertEqual((Decimal(limit["value_in_metric_unit"]), limit["policy"]), (Decimal("0.90"), "ADVISORY"))
        self.assertTrue(all(source.get("url") for source in limit["sources"]))
        code, _, err = dfx("rules", "show", "NO.SUCH.RULE")
        self.assertEqual((code, error_code(err)), (4, "RULE_UNKNOWN"))
        with TempDir() as tmp:
            pack = fx.write_json(tmp / "pack.json", rule_pack())
            code, out, err = dfx("rules", "validate", pack)
            self.assertEqual((code, out and out["status"], out and out["kind"]), (0, "VALID", "OVERLAY"), err)
            bad = rule_pack()
            bad["limits"][0]["unit"] = "mm"  # a ratio limit in a length unit
            code, out, err = dfx("rules", "validate", fx.write_json(tmp / "bad.json", bad))
            self.assertEqual((code, out, error_code(err)), (4, None, "PROFILE_INVALID"))


# --------------------------------------------------------------------------------------------- with the Engine

@requires_engine
class ReadOnlyInputs(unittest.TestCase):
    """Project, saved run and assembly plan are byte-identical after every form of ``dfx check``; the Engine still
    reports the run CURRENT (and its files consistent) and the report records that freshness."""

    def freshness(self, run: Path, project: Path) -> dict:
        result = engine("results", "freshness", run, "--project", project, "--verify")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)  # 0 = CURRENT
        return json.loads(result.stdout)

    def test_inputs_unchanged_and_run_current(self) -> None:
        with TempDir() as tmp:
            project = fx.write_json(tmp / "train.json", fa.lens_train_x())
            requirements = fx.write_json(tmp / "req.json", {"schema": "os-optics-kit.dfx-requirements",
                                                             "schema_version": 1, "parts": {}})
            ran = engine("project", "run", project, "--out-dir", tmp / "run")
            self.assertEqual(ran.returncode, 0, ran.stderr)
            run = tmp / "run"
            inputs = [project, requirements, run]
            plan = None
            if catalog_available():  # an assembly plan binds the public optical catalog
                mechanical = tmp / "mechanical.json"
                mechanical.write_bytes(fa.mechanical_bytes())
                derived = engine("assembly", "plan", "derive", project, "--out", tmp / "plan", "--mechanical",
                                 mechanical, "--run", run)
                self.assertEqual(derived.returncode, 0, derived.stderr)
                plan = tmp / "plan"
                inputs += [mechanical, plan]
            before = tree(*inputs)
            self.assertEqual(self.freshness(run, project)["freshness"], "CURRENT")

            checks = [("run-p", [run, "--project", project, "--requirements", requirements]),
                      ("run", [run]), ("project", [project, "--requirements", requirements])]
            if plan is not None:
                checks += [("run-plan", [run, "--project", project, "--plan", plan]), ("plan", [plan]),
                           ("project-plan", [project, "--plan", plan])]
            for name, argv in checks:
                code, out, err = dfx("check", *argv, "--out", tmp / "out" / name)
                self.assertEqual(code, 0, (name, err))
                assert out is not None
                self.assertEqual(out["status"], "REPORTED", name)
            self.assertEqual(tree(*inputs), before)

            state = self.freshness(run, project)
            self.assertEqual((state["freshness"], state["integrity"]["consistent"]), ("CURRENT", True))
            for name in ("run-p", "run-plan") if plan is not None else ("run-p",):
                record = read_report(tmp / "out" / name)["inputs"]["run"]
                self.assertEqual((record["freshness"], record["checked_against"]), ("CURRENT", "PROJECT"), name)
            self.assertEqual(read_report(tmp / "out" / "run")["inputs"]["run"]["freshness"], "CURRENT")
            if plan is not None:
                self.assertEqual(engine("assembly", "plan", "show", plan).returncode, 0)  # still a verified plan
                self.assertEqual(read_report(tmp / "out" / "plan")["inputs"]["source"]["kind"], "PLAN")


@requires_engine
class EntryPoints(unittest.TestCase):
    """``dfx check`` on a Project with a FAIL (two lenses overlap: DFA), warnings (DFM) and a clean DFT family: family
    selection, rules, packs, --skip and both gate levels."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_context = TempDir()
        cls.tmp = cls.tmp_context.__enter__()
        cls.project = fx.write_json(cls.tmp / "overlap.json", fa.overlapping_project())
        cls.runs = 0

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp_context.__exit__(None, None, None)

    def check(self, *argv: str | Path, expected: int = 0) -> tuple[dict, dict]:
        type(self).runs += 1
        out_dir = self.tmp / f"out{self.runs}"
        code, out, err = dfx("check", self.project, "--out", out_dir, *argv)
        self.assertEqual(code, expected, (argv, err))
        assert out is not None
        self.assertEqual(out["status"], "GATED" if expected else "REPORTED", argv)
        return out, read_report(out_dir)

    def test_no_gate_reports_fail_rows_and_exits_zero(self) -> None:
        out, report = self.check()
        self.assertEqual(out["gate"], {"fail_on": "none", "tripped": False})
        self.assertEqual(out["worst_status"], "FAIL")
        self.assertTrue([row for row in report["rows"] if row["outcome"] == "FAIL"])
        self.assertEqual(report["inputs"]["source"]["kind"], "PROJECT")

    def test_fail_on_trips_only_at_its_level(self) -> None:
        cases = ((("--fail-on", "fail"), 1), (("--fail-on", "warning"), 1),
                 (("--family", "dfm", "--fail-on", "fail"), 0), (("--family", "dfm", "--fail-on", "warning"), 1),
                 (("--family", "dft", "--fail-on", "warning"), 0),
                 (("--skip", "DFA.OVERLAP", "--fail-on", "fail"), 0), (("--fail-on", "none"), 0))
        for argv, expected in cases:
            out, report = self.check(*argv, expected=expected)
            self.assertEqual(out["gate"], {"fail_on": argv[-1], "tripped": bool(expected)}, argv)
            if "--skip" in argv:
                self.assertEqual(rows_of(report, rule_id="DFA.OVERLAP"), [])
                self.assertEqual(report["selection"]["skip"], ["DFA.OVERLAP"])

    def test_plan_errors_trip_the_fail_gate(self) -> None:
        if not catalog_available():
            self.skipTest("no public optical catalog installed: an assembly plan binds one")
        plan = fa.derive_plan(fa.lens_train_x(l2_height_mm=-300.0), self.tmp / "below-board-plan")
        before = fa.tree_digest(plan)
        code, out, err = dfx("check", plan, "--family", "dfa", "--fail-on", "fail", "--out", self.tmp / "plan-gate")
        self.assertEqual(code, 1, err)
        assert out is not None
        self.assertEqual((out["status"], out["families"]["DFA"]), ("GATED", "FAIL"))
        report = read_report(self.tmp / "plan-gate")
        self.assertIn("FAIL", {row["outcome"] for row in rows_of(report, rule_id="DFA.PLAN_ERRORS")})
        code, out, err = dfx("check", plan, "--family", "dfa", "--out", self.tmp / "plan-report")
        self.assertEqual((code, out and out["status"]), (0, "REPORTED"), err)
        self.assertEqual(fa.tree_digest(plan), before)

    def test_family_combinations_select_identical_rows(self) -> None:
        single = {}
        for family in ("DFM", "DFA", "DFT"):
            out, report = self.check("--family", family.lower())
            self.assertEqual({name for name, status in out["families"].items() if status is not None}, {family})
            self.assertEqual({row["family"] for row in report["rows"]}, {family})
            single[family] = rows_of(report, family)
        combinations = ((("--family", "dfm,dfa"), {"DFM", "DFA"}), (("--family", "dfa,dft"), {"DFA", "DFT"}),
                        (("--family", "dfm", "--family", "dft"), {"DFM", "DFT"}),
                        (("--family", "all"), {"DFM", "DFA", "DFT"}), ((), {"DFM", "DFA", "DFT"}))
        for argv, families in combinations:
            out, report = self.check(*argv)
            self.assertEqual({name for name, status in out["families"].items() if status is not None}, families, argv)
            self.assertEqual(report["selection"]["families_default"], argv == (), argv)
            for family in ("DFM", "DFA", "DFT"):
                self.assertEqual(rows_of(report, family), single[family] if family in families else [], (argv, family))

    def test_rule_selection_and_rule_pack(self) -> None:
        _, default = self.check("--rule", RATIO_RULE)
        self.assertEqual({row["rule_id"] for row in default["rows"]}, {RATIO_RULE})
        self.assertEqual({(Decimal(row["limit"]["value"]), row["limit"]["policy"]) for row in default["rows"]},
                         {(Decimal("0.90"), "ADVISORY")})
        pack = fx.write_json(self.tmp / "pack.json", rule_pack())
        out, packed = self.check("--rules", pack, "--rule", RATIO_RULE, "--fail-on", "fail", expected=1)
        self.assertEqual(out["profile"], {"id": "my-pack", "version": "7", "status": "USER_DEFINED"})
        self.assertEqual([(layer["name"], layer["kind"]) for layer in packed["profile"]["layers"]],
                         [("public-screening", "BASE"), ("pack.json", "OVERLAY")])
        self.assertEqual([row["subject"]["id"] for row in packed["rows"]],
                         [row["subject"]["id"] for row in default["rows"]])
        for row in packed["rows"]:
            self.assertEqual((row["limit"]["limit_id"], Decimal(row["limit"]["value"]), row["limit"]["policy"],
                              row["outcome"]), (RATIO_LIMIT, Decimal("0.85"), "HARD", "FAIL"))
            self.assertEqual(row["profile"], {"profile_id": "my-pack", "profile_version": "7",
                                              "profile_status": "USER_DEFINED"})
        _, overlay = self.check("--overlay", pack, "--rule", RATIO_RULE)  # --rules is --overlay
        self.assertEqual(overlay["rows"], packed["rows"])


@requires_engine
class BundledExample(unittest.TestCase):
    """``docs/examples/dfx``: a conic asphere whose glass the public-screening DFM accepts, whose 0.7 um PV form requirement no
    public method can be shown to verify; a user-qualified uncertainty gives the ratio 3.5 (below 4: manual review)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_context = TempDir()
        tmp = cls.tmp_context.__enter__()
        base = ["check", EXAMPLES / "project.json", "--requirements", EXAMPLES / "requirements.json", "--family",
                "dfm,dft"]
        cls.results = {}
        for name, extra in (("public", []), ("qualified", ["--overlay", EXAMPLES / "user-uncertainty.json"])):
            code, out, err = dfx(*base, *extra, "--out", tmp / name)
            assert code == 0, err
            cls.results[name] = (out, read_report(tmp / name), (tmp / name / "dfx.md").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp_context.__exit__(None, None, None)

    def test_dfm_passes_and_dft_cannot_verify(self) -> None:
        out, report, _ = self.results["public"]
        self.assertEqual(out["profile"]["id"], "public-screening")
        self.assertEqual((out["families"]["DFM"], out["families"]["DFA"]), ("UNKNOWN", None))
        # a Project alone holds no traced rays and no mount; everything the glass itself decides passes
        open_rows = {(row["rule_id"], row["outcome"], row["reason"]) for row in rows_of(report, "DFM")
                     if row["outcome"] not in ("PASS", "NOT_APPLICABLE")}
        self.assertEqual(open_rows, {("FAB.AOI.MAX", "NOT_EVALUATED", "NO_SAVED_RUN"),
                                     ("FAB.AOI.RANGE", "NOT_EVALUATED", "NO_SAVED_RUN"),
                                     ("FAB.CA.MOUNT.MIN", "NOT_EVALUATED", "NO_MOUNT_STATED")})
        for rule_id in ("DFT.FORM_METHOD.STANDARD", "DFT.FORM_METHOD.ANY"):
            self.assertEqual(row_for(report, rule_id, "A1/S1@CLEAR")["outcome"], "PASS", rule_id)
        ratio = row_for(report, "DFT.FORM_TUR.MIN", "A1/S1@CLEAR")
        self.assertEqual((ratio["outcome"], ratio["reason"]), ("NOT_EVALUATED", "NO_QUALIFIED_UNCERTAINTY"))
        self.assertIsNone(ratio["metric"]["value"])

    def test_qualified_uncertainty_gives_manual_review(self) -> None:
        out, report, _ = self.results["qualified"]
        self.assertEqual(out["families"]["DFM"], "UNKNOWN")
        ratio = row_for(report, "DFT.FORM_TUR.MIN", "A1/S1@CLEAR")
        self.assertEqual(Decimal(ratio["metric"]["value"]), Decimal("3.5"))
        self.assertEqual(ratio["outcome"], "MANUAL_REVIEW")
        self.assertEqual([(layer["name"], layer["kind"], layer["status"]) for layer in report["profile"]["layers"]],
                         [("public-screening", "BASE", "PUBLIC_SCREENING"),
                          ("user-uncertainty.json", "OVERLAY", "USER_DEFINED")])
        # the overlay adds a measurement uncertainty only: DFM is unchanged, its limits still from the bundled layer
        # (a row without a limit names the effective profile)
        def without_profile(rows: list[dict]) -> list[dict]:
            return [{key: value for key, value in row.items() if key != "profile"} for row in rows]

        self.assertEqual(without_profile(rows_of(report, "DFM")),
                         without_profile(rows_of(self.results["public"][1], "DFM")))
        self.assertEqual({row["profile"]["profile_id"] for row in rows_of(report) if row.get("limit")},
                         {"public-screening"})

    def test_notice_and_cited_limit_sources(self) -> None:
        for name, (out, report, markdown) in self.results.items():
            self.assertTrue(any(NOTICE in notice for notice in out["notices"]), name)
            self.assertTrue(any(NOTICE in notice for notice in report["notices"]), name)
            self.assertIn(NOTICE, markdown, name)
            sources = {source["source_id"]: source for source in report["sources"]}
            cited = {ref for row in report["rows"] if row.get("limit") for ref in row["limit"]["source_refs"]}
            self.assertTrue(cited, name)
            for ref in sorted(cited):
                self.assertIn(ref, sources, (name, ref))
                self.assertTrue(sources[ref].get("url") and sources[ref].get("evidence_type"), (name, ref))


@requires_engine
class UncertaintyApplicability(unittest.TestCase):
    """A qualified uncertainty stated for other surfaces never gives the example's conic (tested over Ø36) a ratio:
    free-text conditions alone are refused, structured ones that exclude the surface leave the row NOT_EVALUATED."""

    def overlay(self, tmp: Path, **fields: object) -> Path:
        document = json.loads((EXAMPLES / "user-uncertainty.json").read_text(encoding="utf-8"))
        uncertainty = document["methods"][0]["expanded_uncertainty"]
        uncertainty.pop("applies_to", None)
        uncertainty.update(value="10", conditions="Only qualified for flat surfaces up to diameter 20 mm.", **fields)
        return fx.write_json(tmp / "overlay.json", document)

    def check(self, tmp: Path, overlay: Path) -> tuple[int, str, Path]:
        out = tmp / "out"
        code, _, err = dfx("check", EXAMPLES / "project.json", "--requirements", EXAMPLES / "requirements.json",
                           "--family", "dft", "--overlay", overlay, "--out", out)
        return code, err, out

    def test_free_text_conditions_give_no_number(self) -> None:
        with TempDir() as tmp:
            code, err, out = self.check(tmp, self.overlay(tmp))
            self.assertEqual(code, 0, err)
            ratio = row_for(read_report(out), "DFT.FORM_TUR.MIN", "A1/S1@CLEAR")
            self.assertEqual((ratio["outcome"], ratio["status"], ratio["reason"]),
                             ("NOT_EVALUATED", "UNKNOWN", "UNCERTAINTY_UNBOUND"))
            self.assertIsNone(ratio["metric"]["value"])

    def test_structured_conditions_exclude_the_surface(self) -> None:
        for fields in ({"applies_to": {"surface_shape": "PLANE", "test_diameter_mm": "[0,20]"}},
                       {"subjects": ["A2"]}):
            with self.subTest(fields=fields), TempDir() as tmp:
                code, err, out = self.check(tmp, self.overlay(tmp, **fields))
                self.assertEqual(code, 0, err)
                ratio = row_for(read_report(out), "DFT.FORM_TUR.MIN", "A1/S1@CLEAR")
                self.assertEqual((ratio["outcome"], ratio["reason"]), ("NOT_EVALUATED", "UNCERTAINTY_NOT_APPLICABLE"))
                self.assertIsNone(ratio["metric"]["value"])


@requires_engine
class ProfileOverride(unittest.TestCase):
    """A user edits the exported table (one limit value and its policy, the profile version), imports it and checks
    with it as a profile file and as the table directory itself; export -> import -> export is byte-identical."""

    def test_export_edit_import_check(self) -> None:
        with TempDir() as tmp:
            code, out, err = dfx("profile", "export", "--profile", "public-screening", "--out", tmp / "bundled")
            self.assertEqual((code, out and out["status"]), (0, "EXPORTED"), err)
            code, _, err = dfx("profile", "import", tmp / "bundled", "--out", tmp / "bundled.json")
            self.assertEqual(code, 0, err)
            code, _, err = dfx("profile", "export", "--profile", tmp / "bundled.json", "--out", tmp / "again")
            self.assertEqual(code, 0, err)
            exported = {Path(k).name: v for k, v in tree(tmp / "bundled").items()}
            self.assertTrue(exported)
            self.assertEqual(exported, {Path(k).name: v for k, v in tree(tmp / "again").items()})

            mine = tmp / "mine"
            (tmp / "bundled").rename(mine)
            edit_table(mine / "limits.csv", RATIO_LIMIT, {"value": "0.85", "policy": "HARD"}, "limit_id")
            edit_table(mine / "profile.csv", "profile_version", {"value": "2026.12.1-shop"}, "field")
            code, out, err = dfx("profile", "validate", mine)
            self.assertEqual((code, out and out["status"]), (0, "VALID"), err)
            code, out, err = dfx("profile", "import", mine, "--out", tmp / "mine.json")
            self.assertEqual((code, out and out["status"]), (0, "IMPORTED"), err)

            project = EXAMPLES / "project.json"
            reports = {}
            for name, profile in (("default", None), ("file", tmp / "mine.json"), ("table", mine)):
                argv = ["check", project, "--family", "dfm", "--out", tmp / f"check-{name}"]
                code, out, err = dfx(*argv, *(["--profile", profile] if profile else []))
                self.assertEqual(code, 0, (name, err))
                reports[name] = read_report(tmp / f"check-{name}")
            before = row_for(reports["default"], RATIO_RULE, "A1/S1")
            self.assertEqual((Decimal(before["limit"]["value"]), before["limit"]["policy"], before["outcome"]),
                             (Decimal("0.90"), "ADVISORY", "PASS"))
            for name, form, layer_name in (("file", "FILE", "mine.json"), ("table", "TABLE", "mine")):
                after = row_for(reports[name], RATIO_RULE, "A1/S1")
                self.assertEqual((after["limit"]["limit_id"], Decimal(after["limit"]["value"]),
                                  after["limit"]["policy"], after["outcome"]),
                                 (RATIO_LIMIT, Decimal("0.85"), "HARD", "FAIL"), name)
                self.assertEqual(after["profile"], {"profile_id": "public-screening",
                                                    "profile_version": "2026.12.1-shop",
                                                    "profile_status": "PUBLIC_SCREENING"}, name)
                self.assertEqual([(layer["form"], layer["name"], layer["profile_version"])
                                  for layer in reports[name]["profile"]["layers"]],
                                 [(form, layer_name, "2026.12.1-shop")], name)
            self.assertEqual(reports["file"]["rows"], reports["table"]["rows"])
            self.assertEqual(reports["file"]["profile"]["effective_digest"],
                             reports["table"]["profile"]["effective_digest"])
            unchanged = [row for row in rows_of(reports["default"]) if row["rule_id"] != RATIO_RULE]
            self.assertEqual(unchanged, [dict(row, profile=before["profile"]) for row in rows_of(reports["file"])
                                         if row["rule_id"] != RATIO_RULE])

            # the edited profile's table round trip
            code, _, err = dfx("profile", "export", "--profile", tmp / "mine.json", "--out", tmp / "mine2")
            self.assertEqual(code, 0, err)
            for name in ("limits.csv", "profile.csv", "rules.csv", "sources.csv"):
                self.assertEqual((mine / name).read_bytes(), (tmp / "mine2" / name).read_bytes(), name)
            code, _, err = dfx("profile", "import", tmp / "mine2", "--out", tmp / "mine2.json")
            self.assertEqual(code, 0, err)
            self.assertEqual((tmp / "mine.json").read_bytes(), (tmp / "mine2.json").read_bytes())


@requires_engine
class OutOfScopeNeverPasses(unittest.TestCase):
    """Elements whose surfaces the checker cannot model (a Zernike and a toroidal singlet) give NOT_EVALUATED rows
    with their reason through the command, never PASS, and ``--fail-on unknown`` gates on them."""

    def test_unsupported_elements(self) -> None:
        with TempDir() as tmp:
            project = fx.write_json(tmp / "unsupported.json", lx.unsupported_project())
            code, out, err = dfx("check", project, "--fail-on", "unknown", "--out", tmp / "a")
            self.assertEqual(code, 1, err)
            assert out is not None
            self.assertEqual((out["status"], out["families"]["DFM"]), ("GATED", "OUT_OF_MODEL_SCOPE"))
            report = read_report(tmp / "a")
            for element_id in ("Z1", "TR1"):
                rows = [row for row in report["rows"] if row["subject"].get("element_id") == element_id]
                self.assertTrue(rows, element_id)
                self.assertEqual({(row["outcome"], row["reason"]) for row in rows},
                                 {("NOT_EVALUATED", "SURFACE_SHAPE_UNSUPPORTED")}, element_id)
            code, out, err = dfx("check", project, "--fail-on", "fail", "--out", tmp / "b")
            self.assertEqual((code, out and out["status"]), (0, "REPORTED"), err)


if __name__ == "__main__":
    unittest.main()
