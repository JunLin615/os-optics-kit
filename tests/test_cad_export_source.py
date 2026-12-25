"""The Engine side of ``os-optics-kit cad export`` (``cad.lens_source``) and the shared fixture Projects
(``tests/lens_export_fixtures.py``): selection, element IDs, problems, refusals, and the parts' geometry checked against
the Engine's own optical bodies and thickness facts."""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import unittest

from tests import lens_export_fixtures as fx
from tests.workflow_fixtures import ROOT, TempDir, catalog_available, requires_engine

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import lens_model as lm


def write(directory: Path, name: str, document: dict) -> Path:
    path = directory / name
    path.write_text(json.dumps(document, indent=1), encoding="utf-8")
    return path


def select(document: dict, requested, **kwargs):
    from os_optics_kit.cad import lens_source

    with TempDir() as tmp:
        return lens_source.read_selection(write(tmp, "project.json", document), list(requested), **kwargs)


def refusal(document_or_path, requested, **kwargs) -> wc.WorkflowError:
    from os_optics_kit.cad import lens_source

    with TempDir() as tmp:
        path = document_or_path if isinstance(document_or_path, Path) else write(tmp, "p.json", document_or_path)
        try:
            lens_source.read_selection(path, list(requested), **kwargs)
        except wc.WorkflowError as exc:
            return exc
    raise AssertionError("no refusal")


def model(document: dict, model_id: str) -> dict:
    return next(m for m in document["optical_models"] if m["model_id"] == model_id)["model"]


def parts_by_id(selection) -> dict[str, lm.LensPart]:
    return {p.element_id: p for p in selection.parts}


def codes(selection) -> dict[str, str]:
    return {p.element_id: p.code for p in selection.problems}


@requires_engine
class FixtureTests(unittest.TestCase):
    """Every fixture passes the Engine's Project check with a valid solid report, and builders return fresh copies."""

    def test_fixtures_pass_the_project_check(self):
        from os_optics.local import json_api

        for name in ("several_lenses_project", "unsupported_project", "compound_project", "configured_project"):
            with self.subTest(name):
                checked = json_api.check_project(getattr(fx, name)())
                self.assertTrue(checked.get("ok"), checked.get("error"))
                solids = checked.get("optical_solids")
                if solids is not None:  # (a configured Project is checked per configuration)
                    self.assertEqual(solids["status"], "VALID")
                    self.assertEqual(solids["issues"], [])

    def test_builders_return_fresh_documents(self):
        first = fx.several_lenses_project()
        model(first, "L1")["surfaces"][0]["radius_mm"] = "1"
        first["model_materials"][0]["display_name"] = "changed"
        second = fx.several_lenses_project()
        self.assertEqual(model(second, "L1")["surfaces"][0]["radius_mm"], "50")
        self.assertEqual(second["model_materials"][0]["display_name"], "N-BK7")


@requires_engine
class SelectionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.several = select(fx.several_lenses_project(), ["L1", "L2", "L3", "D1", "C1", "T1", "STOP"])

    def test_glass_elements_and_problems(self):
        parts = parts_by_id(self.several)
        self.assertEqual(list(parts), ["L1", "L2", "L3", "D1:G1", "D1:G2", "C1"])
        self.assertEqual(codes(self.several), {"T1": "THIN_LENS_HAS_NO_BODY", "STOP": "NOT_A_LENS"})
        self.assertEqual(self.several.selected[3], {"requested": "D1", "element_ids": ["D1:G1", "D1:G2"]})
        self.assertEqual(self.several.lens_ids, frozenset({"L1", "L2", "L3", "D1", "D1:G1", "D1:G2", "C1"}))
        self.assertEqual(self.several.project["name"], "project.json")
        self.assertIsNone(self.several.project["catalog_version"])
        self.assertIsNone(self.several.project["configuration"])
        self.assertEqual(len(self.several.project["sha256"]), 64)

    def test_exact_texts_frame_and_records(self):
        parts = parts_by_id(self.several)
        l1 = parts["L1"]
        self.assertEqual((l1.front.radius_text, l1.back.radius_text, l1.centre_thickness_text), ("50", "-50", "5"))
        self.assertEqual((l1.front.role, l1.back.role), (lm.FRONT, lm.BACK))
        self.assertEqual((l1.front.vertex_z_mm, l1.back.vertex_z_mm), (0.0, 5.0))
        self.assertEqual((l1.front.convexity, l1.back.convexity), ("CX", "CX"))
        self.assertEqual(l1.outline, lm.Outline(lm.CIRCLE, (12.7, 12.7), ("12.7", "12.7")))
        self.assertEqual(l1.front.clear_aperture.half_widths_text, ("11.5", "11.5"))
        self.assertEqual(l1.front.coating, lm.Coating(fx.AR_COATING, "ANTI_REFLECTION", "Visible AR R=0.5%",
                                                           ("0", "20"), "AIR_EQUIVALENT"))
        self.assertEqual(l1.material, lm.Material("N-BK7", "N-BK7"))
        self.assertEqual(l1.source, lm.PartSource("L1", None, "DECLARED", model_id="L1",
                                                  display_name="Biconvex singlet R50", custom_part_key="L1",
                                                  description="L1 test part"))
        self.assertEqual((l1.group, l1.glass_index, l1.notes), ((), None, ()))
        self.assertEqual(l1.model_vertex_z_mm, 0.0)

        l2 = parts["L2"]
        self.assertEqual(l2.front.edge, lm.Outline(lm.CIRCLE, (10.0, 10.0), ("10", "10")))
        self.assertIsNone(l2.back.edge)
        self.assertIsNone(l2.back.radius_text)
        self.assertTrue(l2.back.is_plane)
        self.assertIsNone(l2.front.coating)

        l3 = parts["L3"]
        self.assertEqual((l3.front.radius_text, l3.front.conic_text, l3.front.coefficients_text),
                         ("30", "-1.2", ("-0.000002", "0.000000001")))
        self.assertTrue(l3.front.is_aspheric)
        self.assertTrue(l3.back.is_sphere)

        g1, g2 = parts["D1:G1"], parts["D1:G2"]
        self.assertEqual((g1.group, g2.group), (("D1:G2",), ("D1:G1",)))
        self.assertEqual((g1.glass_index, g2.glass_index), (1, 2))
        self.assertEqual((g1.material.material_id, g2.material.material_id), ("N-BK7", "F2"))
        self.assertEqual((g2.front.surface_id, g2.back.surface_id), ("S2", "S3"))
        self.assertEqual((g2.front.radius_text, g2.centre_thickness_text), ("-45.7", "2.5"))
        self.assertEqual(g2.model_vertex_z_mm, 5.0)
        self.assertEqual((g2.front.vertex_z_mm, g2.back.vertex_z_mm), (0.0, 2.5))
        self.assertEqual((g2.front.convexity, g2.back.convexity), ("CC", "CX"))  # a negative meniscus
        self.assertEqual(g2.back.coating.coating_id, fx.AR_COATING)

        c1 = parts["C1"]
        self.assertEqual(c1.outline, lm.Outline(lm.RECTANGLE, (10.0, 6.0), ("10", "6")))
        self.assertEqual(c1.front.cylinder_axis, "X")
        self.assertEqual(c1.front.clear_aperture, lm.Outline(lm.RECTANGLE, (9.0, 5.0), ("9", "5")))
        self.assertFalse(c1.rotational)

    def test_duplicates_and_order(self):
        selection = select(fx.several_lenses_project(), ["D1:G2", "D1", "L1", "L1"])
        self.assertEqual([p.element_id for p in selection.parts], ["D1:G2", "D1:G1", "L1"])
        self.assertEqual([s["requested"] for s in selection.selected], ["D1:G2", "D1", "L1", "L1"])
        self.assertEqual(selection.problems, ())

    def test_source_component_is_not_a_lens(self):
        selection = select(fx.several_lenses_project(), ["SRC"])
        self.assertEqual(codes(selection), {"SRC": "NOT_A_LENS"})
        self.assertEqual(selection.parts, ())

    def test_compound_unit(self):
        selection = select(fx.compound_project(), ["OBJ", "OBJ/STOP", "OBJ/LA_0_1", "OBJ/D2:G1"])
        parts = parts_by_id(selection)
        self.assertEqual(list(parts), ["OBJ/L1", "OBJ/D2:G1", "OBJ/D2:G2", "OBJ/LA"])
        self.assertEqual(selection.selected[0]["element_ids"], ["OBJ/L1", "OBJ/D2:G1", "OBJ/D2:G2", "OBJ/LA"])
        self.assertEqual(selection.selected[2], {"requested": "OBJ/LA_0_1", "element_ids": ["OBJ/LA"]})
        self.assertEqual(codes(selection), {"OBJ/STOP": "NOT_A_LENS"})
        self.assertEqual(selection.lens_ids, frozenset({"OBJ", "OBJ/L1", "OBJ/D2", "OBJ/D2:G1", "OBJ/D2:G2", "OBJ/LA"}))
        meniscus = parts["OBJ/L1"]
        self.assertEqual((meniscus.front.convexity, meniscus.back.convexity), ("CX", "CC"))
        self.assertEqual(meniscus.source, lm.PartSource("OBJ", "L1", "DECLARED", model_id="OBJ-L1",
                                                        display_name="Positive meniscus", custom_part_key="OBJ",
                                                        description="OBJ test part"))
        self.assertEqual(parts["OBJ/D2:G2"].group, ("OBJ/D2:G1",))
        self.assertEqual(parts["OBJ/LA"].notes,
                         ("array member: 2 cells (2 x 1, RECTANGULAR, pitch 5 x 5 mm); the part is one cell",))
        self.assertEqual(parts["OBJ/LA"].centre_thickness_text, "1.2")

    def test_unsupported_shapes(self):
        selection = select(fx.unsupported_project(), ["L1", "Z1", "TR1"])
        self.assertEqual([p.element_id for p in selection.parts], ["L1"])
        problems = {p.element_id: p for p in selection.problems}
        self.assertEqual(problems["Z1"].code, "SURFACE_SHAPE_UNSUPPORTED")
        self.assertEqual(problems["Z1"].surface_id, "S1")
        self.assertEqual(problems["Z1"].details, {"shape": "ZERNIKE"})
        self.assertEqual(problems["TR1"].as_dict()["shape"], "TOROIDAL")

    def test_one_glass_gap_of_a_doublet_unsupported(self):
        document = fx.several_lenses_project()
        model(document, "D1")["surfaces"][2]["sag"] = {"kind": "ZERNIKE", "indexing": "FRINGE",
                                                       "normalization": "PEAK_UNIT", "normalization_radius_mm": "12",
                                                       "terms": [{"index": 5, "value_mm": "0.001"}]}
        selection = select(document, ["D1"])
        self.assertEqual([p.element_id for p in selection.parts], ["D1:G1"])
        self.assertEqual(codes(selection), {"D1:G2": "SURFACE_SHAPE_UNSUPPORTED"})
        self.assertEqual(selection.problems[0].surface_id, "S3")

    def test_problem_codes_of_variants(self):
        def variant(edit):
            document = fx.several_lenses_project()
            edit(document)
            return document

        def off_centre(d):
            model(d, "L1")["surfaces"][0]["aperture_center_mm"] = ["0.5", "0"]

        def holes(d):
            model(d, "L1")["surfaces"][0]["holes"] = [{"center_mm": ["0", "0"], "radius_mm": "1"}]

        def reflecting(d):
            model(d, "L1")["surfaces"][1]["traced"] = "REFLECTED"

        def birefringent(d):  # a crystal plate (the Engine takes plane faces only on a crystal)
            d["model_materials"].append({
                "material_id": "CRYSTAL", "display_name": "Uniaxial crystal", "valid_band_nm": dict(fx.BAND),
                "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": "1.65"},
                "birefringence": {"kind": "UNIAXIAL",
                                  "extraordinary": {"kind": "CONSTANT_INDEX", "refractive_index": "1.48"}}})
            plate = fx.sequence("W1", "Crystal plate", [fx.surface("S1", "0", clear="4"),
                                                        fx.surface("S2", "2", clear="4")], ["CRYSTAL"], edge="5")
            plate["optic_axes"] = [{"material_id": "CRYSTAL", "direction": ["1", "0", "0"]}]
            d["optical_models"].append(plate)
            d["components"].append(fx.component("W1", "W1", 120.0, role="waveplate"))

        def rectangular_own_edge(d):
            model(d, "C1")["surfaces"][0]["edge_half_widths_mm"] = ["9.5", "5.5"]

        def crossing(d):  # centre thickness 3: the surfaces cross between the clear aperture and the rim
            model(d, "L1")["surfaces"][1]["vertex_z_mm"] = "3"

        cases = [(off_centre, "L1", "CLEAR_APERTURE_UNSUPPORTED"), (holes, "L1", "CLEAR_APERTURE_UNSUPPORTED"),
                 (reflecting, "L1", "SURFACE_NOT_TRANSMITTING"), (birefringent, "W1", "MATERIAL_UNSUPPORTED"),
                 (rectangular_own_edge, "C1", "OWN_EDGE_UNSUPPORTED"), (crossing, "L1", "GLASS_BODY_INVALID")]
        for edit, element_id, code in cases:
            with self.subTest(edit.__name__):
                try:
                    selection = select(variant(edit), [element_id, "L3"])
                except wc.WorkflowError as exc:  # the variant itself must be a Project the Engine accepts
                    self.fail(f"{edit.__name__}: {exc.as_dict()}")
                self.assertEqual(codes(selection), {element_id: code})
                self.assertEqual([p.element_id for p in selection.parts], ["L3"])

    def test_configuration(self):
        document = fx.configured_project()
        self.assertEqual(refusal(document, ["L1"]).code, "CONFIGURATION_REQUIRED")
        self.assertEqual(refusal(document, ["L1"], configuration="other").details["configurations"], ["near", "far"])
        self.assertEqual(refusal(fx.several_lenses_project(), ["L1"], configuration="near").code,
                         "CONFIGURATION_UNKNOWN")
        selection = select(document, ["L2"], configuration="far")
        self.assertEqual(selection.project["configuration"], "far")
        self.assertEqual(parts_by_id(selection)["L2"].front.radius_text, "40")

    def test_refusals(self):
        unknown = refusal(fx.several_lenses_project(), ["L1", "NOPE", "D1:G3"])
        self.assertEqual(unknown.code, "ELEMENT_NOT_FOUND")
        self.assertEqual(unknown.details["unknown"], ["NOPE", "D1:G3"])
        self.assertEqual(unknown.details["lens_ids"], ["C1", "D1", "D1:G1", "D1:G2", "L1", "L2", "L3"])
        self.assertIn("L1", str(unknown))
        self.assertEqual(refusal(fx.several_lenses_project(), []).code, "BAD_ARGUMENT")
        self.assertEqual(refusal(fx.several_lenses_project(), ["L1:G1"]).code, "ELEMENT_NOT_FOUND")
        invalid = fx.several_lenses_project()
        model(invalid, "L1")["surfaces"][0]["radius_mm"] = "not a number"
        self.assertEqual(refusal(invalid, ["L1"]).code, "PROJECT_INVALID")
        with TempDir() as tmp:
            self.assertEqual(refusal(tmp / "missing.json", ["L1"]).code, "PROJECT_UNREADABLE")
            (tmp / "bad.json").write_text("{", encoding="utf-8")
            self.assertEqual(refusal(tmp / "bad.json", ["L1"]).code, "PROJECT_UNREADABLE")
            (tmp / "list.json").write_text("[]", encoding="utf-8")
            self.assertEqual(refusal(tmp / "list.json", ["L1"]).code, "PROJECT_UNREADABLE")
            (tmp / "empty-run").mkdir()
            exc = refusal(tmp / "empty-run", ["L1"])
            self.assertEqual(exc.code, "PROJECT_UNREADABLE")
            self.assertNotIn(str(tmp), json.dumps(exc.as_dict()))  # no machine path in the refusal

    def test_saved_run_directory(self):
        from os_optics.local import load_project, run_optical_project
        from os_optics_kit.cad import lens_source

        document = fx.project([fx.source(), fx.component("L1", "L1", 0.0)], [fx.biconvex("L1")],
                              [fx.observation("image", 60.0)])
        with TempDir() as tmp:
            run_optical_project(load_project(document), output_dir=tmp / "run")
            selection = lens_source.read_selection(tmp / "run", ["L1"])
            self.assertEqual(selection.project["name"], "run/project.json")
            self.assertEqual([p.element_id for p in selection.parts], ["L1"])


@requires_engine
class CatalogTests(unittest.TestCase):

    def test_catalog_product(self):
        if not catalog_available():
            self.skipTest("no catalog release is installed")
        from os_optics_kit.cad import lens_source

        try:
            selection = lens_source.read_selection(ROOT / "cases" / "beam-expander" / "project.json", ["L1"])
        except wc.WorkflowError as exc:
            if exc.code != "CATALOG_UNAVAILABLE" or os.environ.get("OS_OPTICS_KIT_REQUIRE_CATALOG") == "1":
                raise
            self.skipTest(f"the case's catalog release is not available: {exc}")
        part = selection.parts[0]
        self.assertEqual(part.source.kind, "CATALOG")
        self.assertTrue(part.source.optical_sku.startswith("OS-OPT-LENS-PCX"))
        self.assertEqual(part.source.catalog_version, selection.project["catalog_version"])
        self.assertIsNone(part.source.model_id)
        self.assertEqual((part.front.radius_text, part.back.radius_text, part.centre_thickness_text),
                         ("25.8", None, "2.6"))
        self.assertEqual(part.front.coating.kind, "ANTI_REFLECTION")
        self.assertIsNotNone(part.front.coating.display_name)
        self.assertEqual(part.material.material_id, "N-BK7")
        self.assertTrue(any(note.startswith("catalog notice: ") for note in part.notes))


# --------------------------------------------------------------------------------------------- geometry vs the Engine

def engine_bodies(document: dict) -> dict:
    """``(instance_id, member_id) -> OpticalBody`` of every SURFACE_SEQUENCE body the Engine builds (members by cell)."""

    from os_optics.local import load_project, lower_project
    from os_optics.optical_solids import body_of

    lowered = lower_project(load_project(document), require_source=False, check_solids=False,
                            require_pattern_files=False)
    out = {}
    for element in lowered.elements:
        for body in element.bodies():
            if getattr(body.model, "model_kind", None) != "SURFACE_SEQUENCE":
                continue
            out[(element.instance_id, body.identity.member_id)] = body_of(
                body, member_id=body.identity.member_id, design_geometry=body.identity.design_geometry,
                instance_id=element.instance_id)
    return out


def engine_gaps(document: dict) -> dict:
    """``(instance_id, member_id, from_surface) -> gap facts`` of the Engine's optical solids report."""

    from os_optics.local import load_project, lower_project
    from os_optics.optical_solids import inspect_lowered

    project = load_project(document)
    report = inspect_lowered(lower_project(project, require_source=False, check_solids=False,
                                           require_pattern_files=False), project)
    return {(e["instance_id"], e.get("member_id"), gap["from_surface"]): gap
            for e in report.elements for gap in e.get("gaps") or []}


def grid(part: lm.LensPart, n: int = 12):
    hx, hy = part.outline.half_widths
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            x, y = hx * i / n, hy * j / n
            if part.outline.contains(x, y):
                yield x, y
    if part.outline.shape == lm.CIRCLE:  # the rim itself
        for k in range(16):
            yield hx * math.cos(k * math.pi / 8), hx * math.sin(k * math.pi / 8)


def all_parts_of(document: dict):
    from os_optics_kit.cad import lens_source

    with TempDir() as tmp:
        path = write(tmp, "project.json", document)
        configured = document.get("configurations")
        conf = configured[0]["configuration_id"] if configured else None
        probe = lens_source.read_selection(path, [next(iter(document["components"]))["instance_id"]],
                                           configuration=conf)
        ids = sorted({i.split(":")[0] for i in probe.lens_ids if "/" in i or ":" not in i})
        return lens_source.read_selection(path, ids, configuration=conf).parts


def engine_document(document: dict) -> dict:
    configured = document.get("configurations")
    if not configured:
        return document
    from os_optics.local.configurations import configured_project

    return configured_project(copy.deepcopy(document), configured[0]["configuration_id"]).payload()


@requires_engine
class EngineGeometryTests(unittest.TestCase):
    """Each part's surfaces, outline and thicknesses are the Engine's: ``LensSurface.z`` against the optical body's
    ``surfaces[i].z`` on a grid over the outline (flat annulus included), the outline against the glass gap's outline,
    centre and edge thickness against the Engine's solid report."""

    def check(self, document: dict, label: str):
        parts = all_parts_of(document)
        self.assertTrue(parts, label)
        document = engine_document(document)
        bodies = engine_bodies(document)
        gaps = engine_gaps(document)
        for part in parts:
            with self.subTest(f"{label} {part.element_id}"):
                member = part.source.member_id
                key = (part.source.component_id, member)
                if key not in bodies:  # an array member: its first cell
                    key = next(k for k in bodies if k[0] == key[0] and (k[1] or "").startswith(f"{member}_"))
                body = bodies[key]
                ids = [s.surface_id for s in body.surfaces]
                i = ids.index(part.front.surface_id)
                self.assertEqual(ids[i + 1], part.back.surface_id)
                glass_number = sum(1 for k in range(i) if body.media[k] not in ("AIR", "VACUUM"))
                outline = body.gap_outlines[glass_number]
                if hasattr(outline, "r"):
                    self.assertEqual(part.outline.shape, lm.CIRCLE)
                    self.assertAlmostEqual(part.outline.radius, outline.r, places=9)
                else:
                    xs = [p[0] for p in outline.points]
                    ys = [p[1] for p in outline.points]
                    self.assertEqual(part.outline.half_widths, (max(xs), max(ys)))
                z0 = part.model_vertex_z_mm
                for x, y in grid(part):
                    for surface, engine in ((part.front, body.surfaces[i]), (part.back, body.surfaces[i + 1])):
                        expected = engine.z(x, y)
                        got = surface.z(x, y)
                        self.assertIsNotNone(got, (surface.surface_id, x, y))
                        self.assertAlmostEqual(got + z0, expected, places=9, msg=(surface.surface_id, x, y))
                facts = gaps[(key[0], key[1], part.front.surface_id)]
                self.assertAlmostEqual(part.centre_thickness_mm, facts["centre_thickness_mm"], places=6)
                self.assertAlmostEqual(part.edge_thickness_mm(), facts["edge_thickness_mm"], places=5)

    def test_fixtures(self):
        for name in ("several_lenses_project", "unsupported_project", "compound_project", "configured_project"):
            self.check(getattr(fx, name)(), name)

    def test_case_projects(self):
        # declared lenses of the shipped cases: a cemented member with own edges (sonnar), even aspheres, a cylinder
        for case in ("sonnar-telephoto-lens", "aspheric-lens", "cylindrical-light-sheet", "achromatic-imaging",
                     "midwave-infrared-imager"):
            document = json.loads((ROOT / "cases" / case / "project.json").read_text(encoding="utf-8"))
            self.check(document, case)


if __name__ == "__main__":
    unittest.main()
