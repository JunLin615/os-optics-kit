"""The table form of a DFX profile (``dfx.table``): export -> import -> export byte-identical, the same effective digest
as the JSON, import refusals located by file, row and column, and the committed table of the bundled profile."""

from __future__ import annotations

import csv
import io
from pathlib import Path
import unittest

from tests import dfx_fixtures_core as fx
from tests.workflow_fixtures import TempDir

from os_optics_kit import workflow_common as wc
from os_optics_kit.dfx import profile as pf
from os_optics_kit.dfx import table

BUNDLED_TABLE = pf.DATA_DIR / "public-screening"


def user_profile() -> dict:
    """The synthetic base with a qualified uncertainty bound by scope and subjects, method configurations, a vendor
    and texts that need CSV quoting."""

    doc = fx.base_profile()
    doc["status"] = pf.USER_DEFINED
    doc["vendor"] = {"name": "Shop, Inc.", "site": "https://shop.example"}
    doc["title"] = 'Shop "A" limits; 测试'
    doc["methods"][0]["expanded_uncertainty"] = {"value": "150", "unit": "nm", "k": "2", "basis": "USER_QUALIFIED",
                                                 "conditions": "20 C,\nlab", "source_refs": ["S-1"],
                                                 "applies_to": {"surface_shape": "SPHERE|PLANE",
                                                                "test_diameter_mm": "[0,50]"},
                                                 "subjects": ["L1/S1", "SN/L4:G1"]}
    doc["methods"][0]["envelope"].update(max_departure_um="2", departure_reference="MINIMAX_SPHERE")
    doc["methods"][0]["configurations"] = [
        {"configuration_id": "TS-F3.3", "title": "Sphere F/3.3, \"stock\"", "envelope": {
            "min_r_number": "3.33", "max_r_number": "19.95", "max_convex_radius_mm": "336", "shapes": ["SPHERE"],
            "inflection_allowed": True},
         "source_refs": ["S-1"], "note": "WD 336"},
        {"configuration_id": "TS-F0.75", "title": "Sphere F/0.75", "envelope": {
            "min_r_number": "0.75", "max_convex_radius_mm": "32.5", "requires": ["max_sag_mm"]}, "source_refs": []},
    ]
    return doc


def export_to(directory: Path, document: dict, base: dict | None = None) -> dict[str, str]:
    files = table.export_tables(document, base)
    directory.mkdir(parents=True, exist_ok=True)
    table.write_tables(files, directory)
    return files


def read_rows(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(path.read_bytes().decode("utf-8-sig"), newline="")))


def write_rows(path: Path, rows: list[list[str]]) -> None:
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    path.write_bytes(("﻿" + buffer.getvalue()).encode("utf-8"))


def edit(path: Path, row_id: str, column: str, value: str) -> int:
    """Set ``column`` of the data row whose first cell is ``row_id``; return its 1-based data row number."""

    rows = read_rows(path)
    index = rows[0].index(column)
    for number, row in enumerate(rows[1:], start=1):
        if row[0] == row_id:
            row[index] = value
            write_rows(path, rows)
            return number
    raise AssertionError(f"no row {row_id} in {path.name}")


class RoundTrip(fx.CatalogPatched):
    def test_export_import_export_identical(self) -> None:
        base = fx.base_profile()
        for document in (fx.base_profile(), user_profile(), fx.overlay(limits=fx.base_profile()["limits"][:1])):
            with TempDir() as tmp:
                first = export_to(tmp / "a", document, base)
                imported = table.load_validated(tmp / "a", base)
                second = export_to(tmp / "b", imported, base)
                self.assertEqual(first, second)
                for name in table.TABLE_FILES:
                    self.assertEqual((tmp / "a" / name).read_bytes(), (tmp / "b" / name).read_bytes(), name)
                self.assertEqual(imported, pf.normalize(document))

    def test_file_form(self) -> None:
        files = table.export_tables(user_profile())
        self.assertEqual(list(files), list(table.TABLE_FILES))
        for name, text in files.items():
            if name.endswith(".csv"):
                self.assertTrue(text.startswith("﻿"), name)
                self.assertNotIn("\r\n", text.replace("20 C,\r\nlab", ""), name)
        limits = read_rows_text(files["limits.csv"])
        self.assertEqual(limits[0], list(table.COLUMNS["limits.csv"]))
        expected = sorted(fx.base_profile()["limits"], key=lambda r: (r["rule_id"], r["limit_id"]))
        self.assertEqual([row[0] for row in limits[1:]], [r["limit_id"] for r in expected])
        methods = read_rows_text(files["methods.csv"])
        header = methods[0]
        self.assertEqual(methods[1][header.index("envelope_shapes")], "SPHERE|PLANE")
        self.assertEqual(methods[1][header.index("envelope_inflection_allowed")], "false")
        self.assertEqual(methods[1][header.index("expanded_uncertainty_conditions")], "20 C,\nlab")
        self.assertEqual(methods[1][header.index("expanded_uncertainty_applies_to")],
                         "surface_shape=SPHERE|PLANE;test_diameter_mm=[0,50]")
        self.assertEqual(methods[1][header.index("expanded_uncertainty_subjects")], "L1/S1|SN/L4:G1")
        self.assertEqual(methods[1][header.index("envelope_departure_reference")], "MINIMAX_SPHERE")
        specs = read_rows_text(files["method_specs.csv"])
        self.assertEqual([row[1] for row in specs[1:]], ["repeatability", "aperture"])
        configurations = read_rows_text(files["method_configurations.csv"])
        header = configurations[0]
        self.assertEqual([(row[0], row[1]) for row in configurations[1:]], [("M-FIZ", "TS-F3.3"), ("M-FIZ", "TS-F0.75")])
        self.assertEqual(configurations[1][header.index("envelope_min_r_number")], "3.33")
        self.assertEqual(configurations[1][header.index("envelope_max_r_number")], "19.95")
        self.assertIn("TS-F3.3", files["PROFILE.md"])
        self.assertIn("PROFILE.md", files)
        self.assertIn("Shop \"A\" limits", files["PROFILE.md"])

    def test_same_digest_as_json(self) -> None:
        with TempDir() as tmp:
            export_to(tmp / "t", fx.base_profile())
            from_table = pf.load(tmp / "t")
            from_json = pf.load(fx.write_json(tmp / "p.json", fx.base_profile()))
            self.assertEqual(from_table.effective_digest, from_json.effective_digest)
            self.assertEqual(from_table.layers[0]["form"], "TABLE")


def read_rows_text(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("﻿"), newline="")))


class ImportRefusals(fx.CatalogPatched):
    def refusal(self, change) -> list[dict]:
        with TempDir() as tmp:
            export_to(tmp / "t", fx.base_profile())
            change(tmp / "t")
            out = tmp / "out.json"
            with self.assertRaises(wc.WorkflowError) as caught:
                table.load_validated(tmp / "t")
            self.assertEqual(caught.exception.code, "TABLE_INVALID")
            self.assertFalse(out.exists())
            return caught.exception.details["problems"]

    def located(self, problems: list[dict]) -> list[tuple]:
        return [(p["code"], p["file"], p["row"], p["column"]) for p in problems]

    def test_profile_problems_located(self) -> None:
        cases = (
            ("L-THICK", "rule_id", "R-NONE", "UNKNOWN_RULE"),
            ("L-THICK", "unit", "deg", "WRONG_UNIT"),
            ("L-THICK", "test_diameter_mm", "[0,10)", "UNSUPPORTED_CONDITION"),
            ("L-THICK", "surface_shape", "TORUS", "UNSUPPORTED_CONDITION"),
            ("L-THICK", "policy", "STRICT", "BAD_POLICY"),
            ("L-THICK", "value", "", "INCOMPLETE_THRESHOLD"),
            ("L-THICK", "value", "1,5", "BAD_NUMBER"),
            ("L-THICK", "outline_diameter_mm", "[0,10", "BAD_SCOPE"),
            ("L-THICK", "outline_diameter_mm", "[5,20)", "AMBIGUOUS_OVERLAP"),
        )
        for row_id, column, value, code in cases:
            rows: dict[str, int] = {}

            def change(directory: Path, row_id=row_id, column=column, value=value, rows=rows) -> None:
                rows["n"] = edit(directory / "limits.csv", row_id, column, value)

            problems = self.refusal(change)
            located = self.located(problems)
            if code == "AMBIGUOUS_OVERLAP":  # reported on the later row (L-THICK-SMALL, data row 8), whole scope
                self.assertEqual(located, [(code, "limits.csv", 8, None)])
                continue
            self.assertIn((code, "limits.csv", rows["n"], column), located, (code, located))

    def test_other_files(self) -> None:
        problems = self.refusal(lambda d: edit(d / "rules.csv", "R-THICK", "comparator", "=="))
        self.assertIn(("BAD_COMPARATOR", "rules.csv"), [p[:2] for p in self.located(problems)])
        problems = self.refusal(lambda d: edit(d / "sources.csv", "S-1", "evidence_type", "BLOG"))
        self.assertEqual(self.located(problems)[0][:2], ("BAD_EVIDENCE_TYPE", "sources.csv"))
        problems = self.refusal(lambda d: edit(d / "methods.csv", "M-FIZ", "envelope_max_sag_mm", "x"))
        self.assertEqual(self.located(problems), [("BAD_NUMBER", "methods.csv", 1, "envelope_max_sag_mm")])
        problems = self.refusal(lambda d: edit(d / "method_specs.csv", "M-FIZ", "value", "x"))
        self.assertIn(("BAD_NUMBER", "method_specs.csv", 1, "value"), self.located(problems))
        problems = self.refusal(lambda d: edit(d / "methods.csv", "M-FIZ", "envelope_max_departure_um", "5"))
        self.assertEqual(self.located(problems), [("MISSING_DEPARTURE_REFERENCE", "methods.csv", 1,
                                                   "envelope_departure_reference")])
        problems = self.refusal(lambda d: edit(d / "profile.csv", "status", "value", "APPROVED"))
        self.assertEqual(self.located(problems), [("BAD_STATUS", "profile.csv", 6, "value")])

    def test_table_problems(self) -> None:
        def add_column(directory: Path) -> None:
            rows = read_rows(directory / "limits.csv")
            write_rows(directory / "limits.csv", [rows[0] + ["colour"]] + [row + [""] for row in rows[1:]])

        self.assertEqual(self.located(self.refusal(add_column)), [("UNKNOWN_COLUMN", "limits.csv", None, "colour")])

        def drop_column(directory: Path) -> None:
            rows = read_rows(directory / "rules.csv")
            index = rows[0].index("title")
            write_rows(directory / "rules.csv", [row[:index] + row[index + 1:] for row in rows])

        self.assertEqual(self.located(self.refusal(drop_column)), [("MISSING_COLUMN", "rules.csv", None, "title")])
        problems = self.refusal(lambda d: edit(d / "rules.csv", "R-THICK", "enabled", "yes"))
        self.assertEqual(self.located(problems), [("BAD_BOOLEAN", "rules.csv", 5, "enabled")])  # rows sorted by id
        problems = self.refusal(lambda d: edit(d / "limits.csv", "L-THICK", "source_refs", "S-1||S-2"))
        self.assertEqual(self.located(problems)[0][:2], ("BAD_LIST", "limits.csv"))
        problems = self.refusal(lambda d: (d / "extra.csv").write_text("a\n", encoding="utf-8"))
        self.assertEqual(self.located(problems), [("UNKNOWN_FILE", "extra.csv", None, None)])
        problems = self.refusal(lambda d: (d / "profile.csv").unlink())
        self.assertEqual(self.located(problems)[0][:2], ("MISSING_FILE", "profile.csv"))
        problems = self.refusal(lambda d: edit(d / "method_specs.csv", "M-FIZ", "method_id", "M-NONE"))
        self.assertEqual(self.located(problems)[0][:2], ("UNKNOWN_METHOD", "method_specs.csv"))

        def short_row(directory: Path) -> None:
            rows = read_rows(directory / "rules.csv")
            rows[1] = rows[1][:2]
            write_rows(directory / "rules.csv", rows)

        self.assertEqual(self.located(self.refusal(short_row))[0][:3], ("BAD_ROW", "rules.csv", 1))

    def test_a_table_exported_before_the_coating_scope_existed_still_imports(self) -> None:
        with TempDir() as tmp:
            export_to(tmp / "a", user_profile())
            rows = read_rows(tmp / "a" / "limits.csv")
            index = rows[0].index("coating_kind")
            self.assertEqual({row[index] for row in rows[1:]}, {""})  # none of its limits is scoped by the coating
            whole = table.load_validated(tmp / "a")
            write_rows(tmp / "a" / "limits.csv", [row[:index] + row[index + 1:] for row in rows])
            self.assertEqual(table.load_validated(tmp / "a"), whole)

    def user_refusal(self, change) -> list[dict]:
        with TempDir() as tmp:
            export_to(tmp / "t", user_profile())
            change(tmp / "t")
            with self.assertRaises(wc.WorkflowError) as caught:
                table.load_validated(tmp / "t")
            self.assertEqual(caught.exception.code, "TABLE_INVALID")
            return caught.exception.details["problems"]

    def test_configuration_and_uncertainty_problems_located(self) -> None:
        def edit_configuration(directory: Path, configuration_id: str, column: str, value: str) -> None:
            path = directory / "method_configurations.csv"
            rows = read_rows(path)
            for row in rows[1:]:
                if row[1] == configuration_id:
                    row[rows[0].index(column)] = value
            write_rows(path, rows)

        problems = self.user_refusal(lambda d: edit_configuration(d, "TS-F0.75", "envelope_max_convex_radius_mm", "x"))
        self.assertEqual(self.located(problems), [("BAD_NUMBER", "method_configurations.csv", 2,
                                                   "envelope_max_convex_radius_mm")])
        problems = self.user_refusal(lambda d: edit_configuration(d, "TS-F0.75", "source_refs", "S-NONE"))
        self.assertEqual(self.located(problems), [("UNKNOWN_SOURCE", "method_configurations.csv", 2, "source_refs")])
        problems = self.user_refusal(lambda d: edit_configuration(d, "TS-F0.75", "configuration_id", "TS-F3.3"))
        self.assertEqual([p[0] for p in self.located(problems)], ["DUPLICATE_ID"])
        problems = self.user_refusal(lambda d: edit_configuration(d, "TS-F0.75", "method_id", "M-NONE"))
        self.assertEqual(self.located(problems)[0][:2], ("UNKNOWN_METHOD", "method_configurations.csv"))
        problems = self.user_refusal(lambda d: edit(d / "methods.csv", "M-FIZ", "expanded_uncertainty_applies_to",
                                                    "surface_shape=TORUS"))
        self.assertEqual(self.located(problems), [("UNSUPPORTED_CONDITION", "methods.csv", 1,
                                                   "expanded_uncertainty_applies_to")])
        problems = self.user_refusal(lambda d: edit(d / "methods.csv", "M-FIZ", "expanded_uncertainty_applies_to",
                                                    "surface_shape"))
        self.assertEqual(self.located(problems), [("BAD_SCOPE", "methods.csv", 1, "expanded_uncertainty_applies_to")])

        def unbind(directory: Path) -> None:
            edit(directory / "methods.csv", "M-FIZ", "expanded_uncertainty_applies_to", "")
            edit(directory / "methods.csv", "M-FIZ", "expanded_uncertainty_subjects", "")

        with TempDir() as tmp:  # an unbound U imports (it is never used for a number) and keeps no binding
            export_to(tmp / "t", user_profile())
            unbind(tmp / "t")
            imported = table.load_validated(tmp / "t")
            method = next(m for m in imported["methods"] if m["method_id"] == "M-FIZ")
            self.assertFalse(method["expanded_uncertainty"].get("applies_to"))
            self.assertFalse(method["expanded_uncertainty"].get("subjects"))

    def test_markdown_not_read(self) -> None:
        with TempDir() as tmp:
            export_to(tmp / "t", fx.base_profile())
            (tmp / "t" / "PROFILE.md").write_text("edited by hand", encoding="utf-8")
            self.assertEqual(table.load_validated(tmp / "t"), pf.normalize(fx.base_profile()))


class BundledTable(unittest.TestCase):
    def test_committed_table_is_a_fresh_export(self) -> None:
        """``dfx/data/public-screening/`` is the generated table of the bundled profile (regenerate it with
        ``os-optics-kit dfx profile export --profile public-screening --out <it> --overwrite``)."""

        files = table.export_tables(pf.load().document)
        self.assertTrue(BUNDLED_TABLE.is_dir(), BUNDLED_TABLE)
        self.assertEqual(sorted(p.name for p in BUNDLED_TABLE.iterdir()), sorted(files))
        for name, text in files.items():
            self.assertEqual((BUNDLED_TABLE / name).read_bytes(), text.encode("utf-8"), name)

    def test_bundled_table_imports(self) -> None:
        self.assertEqual(table.load_validated(BUNDLED_TABLE), pf.load().document)


class SlopeWindowScope(unittest.TestCase):
    """The ``slope_window_mm`` scope attribute survives table export -> import -> export and validation."""

    def test_window_row_round_trip(self) -> None:
        base = pf.load().document
        overlay = {"schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
                   "profile_id": "shop-slope", "profile_version": "1", "status": pf.USER_DEFINED,
                   "limits": [{"limit_id": "SCR.SLOPE_ERR.PRECISION.SHOP", "rule_id": "SCR.SLOPE_ERR.PRECISION",
                               "scope": {"process": "CNC_ASPHERE", "slope_window_mm": "[100,100]"}, "value": "0.5",
                               "unit": "um/mm", "policy": "ADVISORY", "basis": "USER_DEFINED",
                               "source_refs": ["S-EO-ASPH"]}]}
        with TempDir() as tmp:
            first = export_to(tmp / "a", overlay, base)
            self.assertIn("slope_window_mm", read_rows(tmp / "a" / "limits.csv")[0])
            imported = table.load_validated(tmp / "a", base)
            self.assertEqual(fx.by_id(imported["limits"], "limit_id", "SCR.SLOPE_ERR.PRECISION.SHOP")["scope"],
                             {"process": "CNC_ASPHERE", "slope_window_mm": "[100,100]"})
            self.assertEqual(export_to(tmp / "b", imported, base), first)
            edit(tmp / "a" / "limits.csv", "SCR.SLOPE_ERR.PRECISION.SHOP", "slope_window_mm", "[100,1]")
            with self.assertRaises(wc.WorkflowError) as caught:
                table.load_validated(tmp / "a", base)
            self.assertIn("slope_window_mm", str(caught.exception.details))


if __name__ == "__main__":
    unittest.main()
