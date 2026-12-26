"""The ``part_id`` a spec or requirements entry states: ``os_optics_kit.cad.part_ids``, the command ``cad spec``, and what
``cad export``, ``export manufacturing`` and ``dfx check`` do when an entry was written for another lens.
"""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from os_optics_kit import cad_tool, cli, dfx_tool, workflow_common as wc
from os_optics_kit.cad import lens_source, lens_spec, part_ids
from os_optics_kit.dfx import requirements as rq
from tests import lens_export_fixtures as fx
from tests.test_cad_export import requires_cad
from tests.workflow_fixtures import ROOT, TempDir, invoke, requires_engine

A, B, C, D = (f"P-{letter * 10}" for letter in "ABCD")


def entry(part_id: str | None = None, **fields) -> dict:
    return {**({} if part_id is None else {"part_id": part_id}), **fields}


class MismatchTests(unittest.TestCase):
    def found(self, parts: dict, current: dict) -> dict[str, tuple]:
        return {m.entry: (m.part_id, m.current, m.now) for m in part_ids.mismatches(parts, current)}

    def test_an_entry_is_compared_with_the_part_it_states(self):
        for name, parts, current, expected in (
                ("same", {"L1": entry(A)}, {"L1": A}, {}),
                ("none stated", {"L1": entry()}, {"L1": A}, {}),
                ("changed", {"L1": entry(A)}, {"L1": B}, {"L1": (A, B, ())}),
                ("swapped", {"L1": entry(A), "L2": entry(B)}, {"L1": B, "L2": A},
                 {"L1": (A, B, ("L2",)), "L2": (B, A, ("L1",))}),
                ("one inserted before", {"L1": entry(A)}, {"L1": B, "L2": A}, {"L1": (A, B, ("L2",))}),
                ("removed", {"L2": entry(B)}, {"L1": B}, {"L2": (B, None, ("L1",))}),
                ("an equal part with its own entry", {"L1": entry(A), "L2": entry(A)}, {"L1": A, "L2": B},
                 {"L2": (A, B, ())}),
                ("no exportable part", {"L1": entry(A)}, {"L1": None}, {})):
            with self.subTest(name):
                self.assertEqual(self.found(parts, current), expected)

    def selection(self, **current) -> SimpleNamespace:
        return SimpleNamespace(part_ids=current, project={"name": "lens.json", "configuration": None})

    def test_a_refusal_names_the_parts_and_the_next_step(self):
        doc = SimpleNamespace(name="spec.json", parts={"L1": entry(A), "L2": entry(B)})
        with self.assertRaises(wc.WorkflowError) as caught:
            part_ids.refuse(doc, self.selection(L1=C, L2=C, L3=B), {"L1", "L2", "L3"})
        self.assertEqual(caught.exception.code, "SPEC_PART_MISMATCH")
        details = caught.exception.details
        self.assertEqual(details["mismatches"], [
            {"entry": "L1", "part_id": A, "current_part_id": C, "now": []},
            {"entry": "L2", "part_id": B, "current_part_id": C, "now": ["L3"]}])
        self.assertIn("cad spec lens.json --from spec.json --out NEW.json", details["next"])
        self.assertIn(f"check the values of parts.L1 for the changed lens, then set its part_id to {C}", details["next"])

    def test_the_command_of_the_next_step_holds_names_with_spaces(self):
        doc = SimpleNamespace(name="my spec.json", parts={"L1": entry(A)})
        selection = SimpleNamespace(part_ids={"L1": B, "L2": A}, project={"name": "my lens.json", "configuration": "far end"})
        with self.assertRaises(wc.WorkflowError) as caught:
            part_ids.refuse(doc, selection, {"L1"})
        self.assertIn('cad spec "my lens.json" --configuration "far end" --from "my spec.json" --out', caught.exception.details["next"])

    def test_only_a_selected_lens_counts(self):
        doc = SimpleNamespace(name="spec.json", parts={"L1": entry(A), "L2": entry(B)})
        part_ids.refuse(doc, self.selection(L1=C, L2=B, L3=D), {"L2", "L3"})
        for selected in ({"L1"}, {"L3"}):  # the lens of the entry, and the lens the entry was written for
            with self.assertRaises(wc.WorkflowError):
                part_ids.refuse(doc, self.selection(L1=C, L2=B, L3=A), selected)


class PlaceTests(unittest.TestCase):
    def place(self, parts: dict, current: dict) -> tuple[dict, dict]:
        placed, done = part_ids.place(parts, current)
        return placed, {record["entry"]: record["action"] for record in done}

    def test_each_entry_goes_to_the_lens_it_was_written_for(self):
        placed, actions = self.place({"L1": entry(A, n=1), "L2": entry(B, n=2)}, {"L1": C, "L2": A, "L3": B})
        self.assertEqual(placed, {"L1": entry(C), "L2": entry(A, n=1), "L3": entry(B, n=2)})
        self.assertEqual(actions, {"L1": "ADDED", "L2": "MOVED"})  # (L1, moved to L2, is filed under L1 first)

    def test_an_entry_without_a_part_id_gets_the_one_of_its_lens(self):
        self.assertEqual(self.place({"L1": entry(n=1)}, {"L1": A}), ({"L1": entry(A, n=1)}, {"L1": "RECORDED"}))

    def test_an_entry_of_a_changed_lens_is_never_accepted(self):
        placed, actions = self.place({"L1": entry(A, n=1)}, {"L1": B})
        self.assertEqual((placed, actions), ({"L1": entry(A, n=1)}, {"L1": "CHECK"}))
        self.assertTrue(part_ids.mismatches(placed, {"L1": B}))

    def test_an_entry_without_a_lens_is_left_out_and_said(self):
        self.assertEqual(self.place({"L1": entry(A), "L2": entry(B)}, {"L1": A}),
                         ({"L1": entry(A)}, {"L1": "KEPT", "L2": "LEFT_OUT"}))

    def test_surfaces_that_are_numbered_otherwise_now_are_said(self):
        for old, new, surfaces, said in (("D1:G2", "L2", {"S2": {}}, True), ("L2", "D1:G2", {"S2": {}}, True),
                                         ("D1:G2", "L2", {"*": {}}, False), ("D1:G1", "L2", {"S2": {}}, False),
                                         ("L1", "L2", {"S2": {}}, False)):
            with self.subTest(old=old, new=new, surfaces=surfaces):
                placed, (record, *_) = part_ids.place({old: entry(A, surfaces=surfaces)}, {new: A})
                self.assertEqual((record["action"], "message" in record), ("MOVED", said))
                self.assertEqual(placed[new], entry(A, surfaces=surfaces))

    def test_equal_parts_are_not_guessed(self):
        placed, actions = self.place({"L1": entry(A, n=1)}, {"L1": B, "L2": A, "L3": A})
        self.assertEqual((placed["L1"], actions["L1"]), (entry(A, n=1), "CHECK"))
        self.assertNotIn("L2", placed)


class FieldTests(unittest.TestCase):
    def test_both_files_take_it_for_a_part_only(self):
        with TempDir() as tmp:
            for schema, load, code in ((part_ids.SPEC_SCHEMA, lens_spec.load_spec, "SPEC_INVALID"),
                                       (rq.SCHEMA, rq.load_requirements, "REQUIREMENTS_INVALID")):
                def write(**content) -> Path:
                    path = tmp / "file.json"
                    path.write_text(json.dumps({"schema": schema, "schema_version": 1, **content}), encoding="utf-8")
                    return path

                self.assertEqual(load(write(parts={"L1": entry(A)})).parts["L1"]["part_id"], A)
                for bad in ({"parts": {"L1": entry("P-1")}}, {"defaults": entry(A)}):
                    with self.subTest(schema=schema, bad=bad), self.assertRaises(wc.WorkflowError) as caught:
                        load(write(**bad))
                    self.assertEqual(caught.exception.code, code)


def renumbered(document: dict, **names: str) -> dict:
    """``document`` with its components renamed."""

    document = json.loads(json.dumps(document))
    for component in document["components"]:
        component["instance_id"] = names.get(component["instance_id"], component["instance_id"])
    return document


@requires_engine
class CommandCase(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TempDir())
        self.document = fx.several_lenses_project()
        self.project = self.write("project.json", self.document)

    def write(self, name: str, document: dict) -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def read(self, name: str) -> dict:
        return json.loads((self.tmp / name).read_text(encoding="utf-8"))

    def run_tool(self, tool, *argv) -> tuple[int, dict | None, str]:
        return invoke(tool.main, [str(a) for a in argv])

    def ids(self, document: dict) -> dict:
        return lens_source.read_selection(self.write("ids.json", document), [], all_lenses=True).part_ids


class SpecCommandTests(CommandCase):
    def test_a_new_spec_has_an_entry_with_the_part_id_of_each_lens(self):
        code, reply, err = self.run_tool(cad_tool, "spec", self.project, "--out", self.tmp / "spec.json")
        self.assertEqual((code, reply["status"]), (0, "SPEC_WRITTEN"), err)
        spec = lens_spec.load_spec(self.tmp / "spec.json")
        self.assertEqual(spec.parts, {key: {"part_id": value} for key, value in self.ids(self.document).items()})
        self.assertEqual(list(spec.parts), ["L1", "L2", "L3", "D1:G1", "D1:G2", "C1"])

    def test_an_existing_file_follows_the_lenses(self):
        for schema, field in zip(part_ids.SCHEMAS, ("centre_thickness_tolerance", "centre_thickness_tolerance_mm")):
            with self.subTest(schema):
                ids = self.ids(self.document)
                old = self.tmp / "old.json"
                old.write_text('{"schema": "%s", "schema_version": 1, "parts": {"L1": {"part_id": "%s", '
                               '"%s": 0.050}}}' % (schema, ids["L1"], field), encoding="utf-8")
                edited = self.write("edited.json", renumbered(self.document, L1="L2", L2="L1"))
                code, reply, err = self.run_tool(cad_tool, "spec", edited, "--from", old, "--out", self.tmp / "new.json",
                                                 "--overwrite")
                self.assertEqual((code, reply["parts"][0]["action"], reply["parts"][0]["element"]), (0, "MOVED", "L2"), err)
                new = self.read("new.json")
                self.assertEqual((new["schema"], new["parts"]["L2"]["part_id"], new["parts"]["L1"]),
                                 (schema, ids["L1"], {"part_id": ids["L2"]}))
                self.assertIn(f'"{field}": 0.050', (self.tmp / "new.json").read_text(encoding="utf-8"))

    def test_a_changed_lens_is_left_to_the_user(self):
        old = self.write("old.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1, "parts": {"L1": entry(A)}})
        code, reply, _ = self.run_tool(cad_tool, "spec", self.project, "--from", old, "--out", self.tmp / "new.json")
        self.assertEqual((code, reply["status"], reply["parts"][0]["action"]), (2, "INCOMPLETE", "CHECK"))
        self.assertEqual(self.read("new.json")["parts"]["L1"], entry(A))

    def test_a_glass_of_a_split_doublet_has_other_surface_numbers(self):
        old = self.write("old.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1, "parts": {
            "D1:G2": entry(self.ids(self.document)["D1:G2"], surfaces={"S2": {"radius_tolerance": {"mm": 0.01}}})}})
        edited = json.loads(json.dumps(self.document))
        doublet = next(m for m in edited["optical_models"] if m["model_id"] == "D1")["model"]
        first = doublet["surfaces"][0]["vertex_z_mm"]
        doublet["surfaces"], doublet["media"] = doublet["surfaces"][1:], doublet["media"][1:]
        shift = Decimal(doublet["surfaces"][0]["vertex_z_mm"]) - Decimal(first)
        for number, surface in enumerate(doublet["surfaces"], start=1):
            surface["surface_id"], surface["vertex_z_mm"] = f"S{number}", str(Decimal(surface["vertex_z_mm"]) - shift)
        code, reply, err = self.run_tool(cad_tool, "spec", self.write("split.json", edited), "--from", old,
                                         "--out", self.tmp / "new.json")
        self.assertEqual((code, reply and reply["status"]), (2, "INCOMPLETE"), err)
        self.assertEqual((reply["parts"][0]["action"], reply["parts"][0]["element"]), ("MOVED", "D1"))
        self.assertIn("check which surface the values of S2 are for", reply["parts"][0]["message"])

    def triplet(self) -> dict:
        """``self.document`` with a third glass cemented before D1 (a 3 mm F2 layer, R 100): D1's glasses N-BK7 and F2 are
        now D1:G2 and D1:G3, their surfaces S2 to S4, at the same place along the axis."""

        edited = json.loads(json.dumps(self.document))
        doublet = next(m for m in edited["optical_models"] if m["model_id"] == "D1")["model"]
        old = doublet["surfaces"]
        for number, surface in enumerate(old, start=2):
            surface["surface_id"], surface["vertex_z_mm"] = f"S{number}", str(Decimal(surface["vertex_z_mm"]) + 3)
        doublet["surfaces"] = [fx.surface("S1", "0", clear="11.4", radius="100"), *old]
        doublet["media"] = ["F2", *doublet["media"]]
        component = next(c for c in edited["components"] if c["instance_id"] == "D1")
        component["nominal_pose"]["position_mm"][2] -= 3
        return edited

    def test_surfaces_stay_with_their_face_when_a_doublet_becomes_a_triplet(self):
        form = {"form": "3/ 1(0.5)"}
        old = self.write("old.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1, "parts": {
            "D1:G2": entry(surfaces={"S3": form}), "D1:G1": entry(surfaces={"S1": {"form": "3/ 2(1)"}})}})
        code, reply, err = self.run_tool(cad_tool, "spec", self.project, "--from", old, "--out", self.tmp / "faces.json")
        self.assertEqual((code, reply["status"]), (0, "SPEC_WRITTEN"), err)
        records = {r["entry"]: r for r in reply["parts"]}
        self.assertEqual((records["D1:G2"]["action"], records["D1:G2"]["renamed"]), ("RECORDED", {"S3": "back"}))
        self.assertEqual(records["D1:G1"]["renamed"], {"S1": "front"})
        self.assertEqual(self.read("faces.json")["parts"]["D1:G2"]["surfaces"], {"back": form})

        triplet = self.write("triplet.json", self.triplet())
        code, reply, err = self.run_tool(cad_tool, "spec", triplet, "--from", self.tmp / "faces.json",
                                         "--out", self.tmp / "triplet-spec.json")
        self.assertEqual((code, reply["status"]), (0, "SPEC_WRITTEN"), err)
        moved = {r["entry"]: (r["element"], "message" in r) for r in reply["parts"] if r["action"] == "MOVED"}
        self.assertEqual(moved, {"D1:G1": ("D1:G2", False), "D1:G2": ("D1:G3", False)})
        spec = self.read("triplet-spec.json")
        self.assertEqual(spec["parts"]["D1:G3"]["surfaces"], {"back": form})
        doc = lens_spec.load_spec(self.tmp / "triplet-spec.json")
        parts = {p.element_id: p for p in lens_source.read_selection(triplet, [], all_lenses=True).parts}
        specs = {element: lens_spec.resolve(parts[element], doc) for element in ("D1:G2", "D1:G3")}
        forms = {(element, sid): spec.surface(sid).form for element, spec in specs.items() for sid in spec.surfaces}
        self.assertEqual(forms, {("D1:G2", "S2"): "3/ 2(1)", ("D1:G2", "S3"): None, ("D1:G3", "S3"): None,
                                 ("D1:G3", "S4"): "3/ 1(0.5)"})
        self.assertEqual(specs["D1:G3"].sources["surfaces.S4.form"], "spec:parts.D1:G3.surfaces.back")

    def test_a_surface_named_by_its_id_is_said_after_the_same_edit(self):
        old = self.write("old.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1, "parts": {
            "D1:G2": entry(self.ids(self.document)["D1:G2"], surfaces={"S3": {"form": "3/ 1(0.5)"}})}})
        code, reply, _ = self.run_tool(cad_tool, "spec", self.write("triplet.json", self.triplet()), "--from", old,
                                       "--out", self.tmp / "new.json")
        record, = (r for r in reply["parts"] if r["entry"] == "D1:G2" and r["action"] == "MOVED")
        self.assertEqual((code, record["element"]), (2, "D1:G3"))
        self.assertIn("state them under front or back", record["message"])

    def test_a_file_its_own_command_refuses_is_refused(self):
        for schema, code in ((part_ids.SPEC_SCHEMA, "SPEC"), (rq.SCHEMA, "REQUIREMENTS")):
            head = f'{{"schema": "{schema}", "schema_version": '
            for text, error in ((head + '1, "parts": {"L1": {}, "L1": {}}}', "UNREADABLE"), (head + "7}", "INVALID"),
                                (head + '1, "parts": {"L1": {"no_field": 1}}}', "INVALID")):
                with self.subTest(text):
                    old = self.tmp / "old.json"
                    old.write_text(text, encoding="utf-8")
                    exit_code, _, err = self.run_tool(cad_tool, "spec", self.project, "--from", old, "--out", self.tmp / "new.json")
                    self.assertEqual((exit_code, json.loads(err)["error"]["code"]), (4, f"{code}_{error}"))
                    self.assertFalse((self.tmp / "new.json").exists())

    def test_the_project_of_a_run_directory_is_protected(self):
        run = self.tmp / "run"
        run.mkdir()
        self.write("run/project.json", self.document)
        code, _, err = self.run_tool(cad_tool, "spec", run, "--out", run / "project.json", "--overwrite")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_IS_INPUT"))
        self.assertEqual(self.read("run/project.json"), self.document)

    def test_files_are_protected(self):
        old = self.write("old.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1})
        other = self.write("other.json", {})
        for argv, error in ((("--out", other), "OUTPUT_EXISTS"), (("--out", self.project, "--overwrite"), "OUTPUT_IS_INPUT"),
                            (("--from", old, "--out", old, "--overwrite"), "OUTPUT_IS_INPUT"),
                            (("--from", other, "--out", self.tmp / "new.json"), "SPEC_INVALID")):
            with self.subTest(error):
                code, _, err = self.run_tool(cad_tool, "spec", self.project, *argv)
                self.assertEqual((code, json.loads(err)["error"]["code"]), (4, error))
        self.assertEqual((self.read("other.json"), (self.tmp / "new.json").exists()), ({}, False))


class ConsumerTests(CommandCase):
    """A spec written for a design whose L1 and L2 have changed places since."""

    def setUp(self):
        super().setUp()
        self.document = json.loads((ROOT / "tests/data/manufacturing/5000548a.json").read_text(encoding="utf-8"))
        ids = self.ids(self.document)
        self.old_ids = ids
        self.edited = self.write("edited.json", renumbered(self.document, L1="L2", L2="L1"))
        self.spec = self.write("spec.json", {
            "schema": part_ids.SPEC_SCHEMA, "schema_version": 1,
            "parts": {"L1": entry(ids["L1"], centre_thickness_tolerance=0.01), "L3": entry(ids["L3"])}})
        self.requirements = self.write("requirements.json", {
            "schema": rq.SCHEMA, "schema_version": 1,
            "parts": {"L1": entry(ids["L1"], centre_thickness_tolerance_mm="0.01")}})

    def refused(self, tool, *argv) -> dict:
        out = self.tmp / "out"
        code, reply, err = self.run_tool(tool, *argv, "--out", out)
        error = json.loads(err)["error"]
        self.assertEqual((code, reply, error["code"], out.exists()), (4, None, "SPEC_PART_MISMATCH", False))
        return error

    @requires_cad
    def test_a_lens_export_is_refused_only_for_a_lens_concerned(self):
        for lens in ("L1", "L2"):
            error = self.refused(cad_tool, "export", self.edited, "--lens", lens, "--spec", self.spec)
            self.assertEqual([(m["entry"], m["now"]) for m in error["mismatches"]], [("L1", ["L2"])])
        code, reply, err = self.run_tool(cad_tool, "export", self.edited, "--lens", "L3", "--spec", self.spec,
                                         "--out", self.tmp / "out")
        self.assertEqual((code, reply["status"]), (2, "QUOTATION_DRAFT"), err)

    def test_a_manufacturing_table_is_refused_for_either_file(self):
        for option, path in (("--spec", self.spec), ("--requirements", self.requirements)):
            with self.subTest(option):
                error = self.refused(cli, "export", "manufacturing", self.edited, option, path)
                self.assertEqual(error["file"], path.name)

    def test_the_step_named_in_the_refusal_resolves_it(self):
        self.refused(cli, "export", "manufacturing", self.edited, "--spec", self.spec)
        code, _, err = self.run_tool(cad_tool, "spec", self.edited, "--from", self.spec, "--out", self.tmp / "new.json")
        self.assertEqual(code, 0, err)
        code, _, err = self.run_tool(cli, "export", "manufacturing", self.edited, "--spec", self.tmp / "new.json",
                                     "--out", self.tmp / "table")
        self.assertEqual(code, 0, err)
        table = {e["part_id"]: e["centre_thickness_tolerance"]["value"] for e in self.read("table/manufacturing.json")["elements"]}
        self.assertIsNotNone(table[self.old_ids["L1"]])
        self.assertIsNone(table[self.old_ids["L2"]])

    def test_a_check_says_it_and_uses_the_entry_all_the_same(self):
        for option, path in (("--spec", self.spec), ("--requirements", self.requirements)):
            with self.subTest(option):
                out = self.tmp / option.strip("-")
                code, reply, err = self.run_tool(dfx_tool, "check", self.edited, "--family", "dfm", option, path, "--out", out)
                self.assertEqual(code, 0, err)
                notice, = (n for n in reply["notices"] if "was written for part" in n)
                self.assertIn(f"parts.L1 was written for part {self.old_ids['L1']}, but L1 is now {self.old_ids['L2']}", notice)
                self.assertIn(f"{self.old_ids['L1']} is now L2", notice)
                self.assertIn("os-optics-kit cad spec edited.json --from", notice)
                for name in ("dfx.md", "dfx.csv"):
                    self.assertIn(self.old_ids["L1"], (out / name).read_text(encoding="utf-8"))
                rows = {r["subject"]["id"]: r for r in json.loads((out / "dfx.json").read_text(encoding="utf-8"))["rows"]
                        if r["rule_id"] == "SCR.CT_TOL.PRECISION"}
                self.assertEqual(rows["L1"]["metric"]["value"], "0.01")

    def test_a_file_without_part_ids_is_used_by_element_id(self):
        plain = self.write("plain.json", {"schema": part_ids.SPEC_SCHEMA, "schema_version": 1,
                                          "parts": {"L1": {"centre_thickness_tolerance": 0.01}}})
        code, _, err = self.run_tool(cli, "export", "manufacturing", self.edited, "--spec", plain, "--out", self.tmp / "t")
        self.assertEqual((code, err), (0, ""))


class GlassTests(CommandCase):
    """The refractive index of a glass, not only its id, is part of the part ID."""

    def with_index(self, dispersion: dict) -> dict:
        document = json.loads(json.dumps(self.document))
        material = next(m for m in document["model_materials"] if m["material_id"] == self.glass)
        material["dispersion"] = dispersion
        return document

    @property
    def glass(self) -> str:
        return self.document["model_materials"][0]["material_id"]

    def part_ids(self, dispersion: dict) -> dict:
        return self.ids(self.with_index(dispersion))

    def test_two_glasses_of_one_name(self):
        low, same, high = (self.part_ids({"kind": "CONSTANT_INDEX", "refractive_index": n}) for n in ("1.50", "1.5", "1.51"))
        self.assertEqual(low, same)
        self.assertTrue([key for key in low if low[key] != high[key]])

    def test_the_order_of_sellmeier_terms_is_no_other_glass(self):
        b, c = ["1.03961212", "0.231792344", "1.01046945"], ["0.00600069867", "0.0200179144", "103.560653"]
        law = {"kind": "SELLMEIER", "b": b, "c_um2": c}
        self.assertEqual(self.part_ids(law), self.part_ids({**law, "b": b[::-1], "c_um2": c[::-1]}))
        self.assertNotEqual(self.part_ids(law), self.part_ids({**law, "b": b[::-1]}))

    def test_where_a_law_holds_is_no_other_glass(self):
        law = {"kind": "TEMPERATURE_SELLMEIER", "s_coefficients": [["1.1", "0.0001"]], "pole_coefficients_um": [["0.1"]],
               "temperature_k_range": ["200", "320"], "reference_temperature_k": "293"}
        self.assertEqual(self.part_ids(law), self.part_ids({**law, "temperature_k_range": ["210", "330"]}))
        self.assertNotEqual(self.part_ids(law), self.part_ids({**law, "reference_temperature_k": "300"}))


class CoatingTests(CommandCase):
    """What a coating does, not only its id, is part of the part ID (L1 and the doublet D1 are coated with
    ``fx.AR_COATING``)."""

    COATED = ("L1", "D1:G1", "D1:G2")

    def with_coating(self, **changes) -> dict:
        document = json.loads(json.dumps(self.document))
        coating = next(c for c in document["model_coatings"] if c["coating_id"] == fx.AR_COATING)
        coating.update(changes)
        return document

    def band(self, **changes) -> list[dict]:
        return [{**self.document["model_coatings"][0]["bands"][0], **changes}]

    def test_another_performance_is_another_part(self):
        before = self.ids(self.document)
        after = self.ids(self.with_coating(bands=self.band(reflectance="0.01", transmittance="0.99")))
        self.assertEqual([k for k in before if before[k] != after[k]], list(self.COATED))
        self.assertNotEqual(before["L1"], self.ids(self.with_coating(valid_aoi_deg={"min_deg": "0", "max_deg": "30",
                                                                                    "status": "DESIGN_BASIS"}))["L1"])

    def test_names_sources_and_spelling_are_the_same_part(self):
        before = self.ids(self.document)["L1"]
        for changes in ({"display_name": "Another name", "basis": "Another source"},
                        {"bands": self.band(reflectance="0.0050", transmittance="0.9950")},
                        {"bands": self.band(status="SPECIFIED")}):
            with self.subTest(changes):
                self.assertEqual(self.ids(self.with_coating(**changes))["L1"], before)


class FaceKeyTests(CommandCase):
    """A surface of an entry may be named by its face (``front``, ``back``) in the lens spec and the requirements file."""

    def doublet_glass(self):
        return next(p for p in lens_source.read_selection(self.project, [], all_lenses=True).parts if p.element_id == "D1:G2")

    def write_doc(self, schema: str, surfaces: dict) -> Path:
        return self.write(f"{schema}.json", {"schema": schema, "schema_version": 1, "parts": {"D1:G2": {"surfaces": surfaces}}})

    def test_both_files_read_a_face(self):
        part = self.doublet_glass()
        spec = lens_spec.resolve(part, lens_spec.load_spec(self.write_doc(part_ids.SPEC_SCHEMA, {
            "front": {"form": "3/ 2(1)"}, "back": {"form": "3/ 1(0.5)"}})))
        self.assertEqual((spec.surface("S2").form, spec.surface("S3").form), ("3/ 2(1)", "3/ 1(0.5)"))
        requirements = rq.part_requirements(part, rq.load_requirements(self.write_doc(rq.SCHEMA, {
            "back": {"radius_tolerance": {"percent": "0.1"}}})))
        self.assertEqual(requirements.surface("S3").radius_tolerance.source,
                         "requirements:parts.D1:G2.surfaces.back.radius_tolerance")
        self.assertIsNone(requirements.surface("S2").radius_tolerance)

    def test_a_surface_under_two_names_or_none_is_refused(self):
        part = self.doublet_glass()
        for surfaces, said in (({"S3": {}, "back": {}}, "S3 of D1:G2 is stated twice: as S3 and as back"),
                               ({"S1": {}}, "D1:G2 has no surface S1 (its surfaces: S2, S3; or front, back)")):
            for schema, read, code in ((part_ids.SPEC_SCHEMA, lambda d: lens_spec.resolve(part, d), "SPEC_INVALID"),
                                       (rq.SCHEMA, lambda d: rq.part_requirements(part, d), "REQUIREMENTS_INVALID")):
                load = lens_spec.load_spec if schema == part_ids.SPEC_SCHEMA else rq.load_requirements
                with self.subTest(surfaces=surfaces, schema=schema), self.assertRaises(wc.WorkflowError) as caught:
                    read(load(self.write_doc(schema, surfaces)))
                self.assertEqual(caught.exception.code, code)
                self.assertIn(said, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
