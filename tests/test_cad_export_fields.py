"""What ``cad export`` does with every field of the Engine's surface and element models (``cad.lens_fields``).

``SAMPLES`` states each optional field once on a small Project. The field's rule says what must follow: the part changes
(CARRIED), the part lists the field as omitted (STATED) or the element is refused with the rule's code (REFUSED). A field
the installed Engine has and the rules or the samples do not fails here, so a new one cannot be dropped in silence.

The diffractive structure is followed through every command that reads the same geometry.
"""

from __future__ import annotations

import csv
import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import lens_fields as lf
from os_optics_kit.cad import lens_model as lm
from os_optics_kit.cad import lens_spec as ls
from tests import lens_export_fixtures as fx
from tests.test_cad_export import SPEC, cad_main, pdf_texts, requires_cad, write
from tests.test_cad_export_spec import circle, complete_defaults, load, part, spec_document, surface
from tests.workflow_fixtures import HAS_ENGINE, TempDir, invoke, requires_engine

RELIEF = {"depth_um": "0.8", "levels": 8}
PHASE = {"normalization_radius_mm": "10", "coefficients_rad": ["-300"], "order": 1, "relief": RELIEF}
ZERNIKE = {"kind": "ZERNIKE", "indexing": "NOLL", "normalization": "RMS_ORTHONORMAL", "normalization_radius_mm": "10",
           "terms": [{"index": 5, "value_mm": "0.001"}]}


def lens(model=None, **surface_2) -> dict:
    """One lens L1 behind a source, with fields added to its back surface."""

    document = fx.project([fx.source(), fx.component("L1", "L1", 0.0)], [model or fx.biconvex("L1")],
                          [fx.observation("image", 60.0)])
    s2 = document["optical_models"][0]["model"]["surfaces"][1]
    s2.update(surface_2)
    for name in [k for k, v in s2.items() if v is None]:
        del s2[name]
    return document


def phase(**changes) -> dict:
    return lens(diffractive={k: v for k, v in {**PHASE, **changes}.items() if v is not None})


def edited(edit, document=None) -> dict:
    document = document or lens()
    edit(document)
    return document


def in_material(**fields) -> dict:
    return edited(lambda p: p["model_materials"][0].update(fields))


def in_model(**fields) -> dict:
    return edited(lambda p: p["optical_models"][0].update(fields))


def in_component(**fields) -> dict:
    return edited(lambda p: p["components"][1].update(fields))


def rectangular(**surface_2) -> dict:
    return lens(fx.rectangular_cylinder("L1"), **surface_2)


FRAME = {"origin": "FIRST_SURFACE_VERTEX", "optical_axis": "+Z", "nominal_propagation": "+Z",
         "symmetry": "ROTATIONAL_ABOUT_LOCAL_Z"}
CONSTANT = {"kind": "CONSTANT_INDEX", "refractive_index": "1.6"}
CRYSTAL = {"birefringence": {"kind": "UNIAXIAL", "extraordinary": CONSTANT}}
PARAXIAL = {"wavelength_nm": "587.5618", "effective_focal_length_mm": "49.2", "back_focal_length_mm": "47.5",
            "front_focal_length_mm": "47.5", "front_principal_plane_z_mm": "1.7", "rear_principal_plane_z_mm": "3.3",
            "status": "DERIVED"}
RATING = {"regime": "CW", "value": "100", "unit": "W/cm", "wavelength_nm": "1064", "beam_diameter_mm": "1",
          "beam_diameter_definition": "1/E2", "basis": "Stated by the author", "status": "DECLARED"}


def crystal_plate() -> dict:
    plate = fx.sequence("L1", "Plate", [fx.surface("S1", "0", clear="9"), fx.surface("S2", "3", clear="9")], ["N-BK7"],
                        edge="10")
    plate["optic_axes"] = [{"material_id": "N-BK7", "direction": ["1", "0", "0"]}]
    return edited(lambda p: p["model_materials"][0].update(CRYSTAL), lens(plate))


#: scope -> field -> (the Project that states it, the Project that does not)
SAMPLES = {
    "surface": {
        "radius_mm": (lens(radius_mm="-60"), lens()),
        "conic": (lens(conic="-0.5"), lens()),
        "aspheric_coefficients": (lens(aspheric_coefficients=["0.000001"]), lens()),
        "odd_aspheric_coefficients": (lens(odd_aspheric_coefficients=["0.00001"]), lens()),
        "rim_finish": (lens(edge_radius_mm="12", rim_finish="FLAT"), lens(edge_radius_mm="12")),
        "surface_quality": (lens(surface_quality={"scratch_dig": "60-40"}), lens()),
        "substrate_free": (edited(lambda p: p["optical_models"][0]["model"].update(
            surfaces=[fx.surface("S1", "0", clear="10", substrate_free=True)], media=[])), None),
        "linear_sag_coefficient": (lens(linear_sag_coefficient="0.001"), lens()),
        "cylinder_axis": (lens(cylinder_axis="X"), lens()),
        "sag": (lens(sag=ZERNIKE), lens()),
        "clear_radius_mm": (lens(clear_radius_mm="11"), lens()),
        "clear_half_widths_mm": (rectangular(clear_half_widths_mm=["8", "5"]), rectangular()),
        "aperture_center_mm": (lens(aperture_center_mm=["0.5", "0"]), lens()),
        "clear_shape": (lens(clear_shape={"kind": "D_SHAPE", "flat_mm": "8", "flat_side": "+X"}), lens()),
        "holes": (lens(holes=[{"center_mm": ["0", "0"], "radius_mm": "1"}]), lens()),
        "scatter": (lens(scatter={"bsdf": "LAMBERTIAN", "fraction": "0.1", "side": "TRANSMIT"}), lens()),
        "diffractive": (phase(), lens()),
        "edge_radius_mm": (lens(edge_radius_mm="12"), lens()),
        "edge_half_widths_mm": (rectangular(edge_half_widths_mm=["9.5", "5.5"]), rectangular()),
        "coating_id": (lens(), lens(coating_id=None)),
    },
    "diffractive": {
        "order": (phase(order=-1), phase()),
        "relief": (phase(), phase(relief=None)),
        "ideal_efficiency": (phase(relief=None, ideal_efficiency=True), phase(relief=None)),
    },
    "relief": {
        "depth_um": (phase(relief={"depth_um": "0.9", "levels": 8}), phase()),
        "design_wavelength_nm": (phase(relief={"design_wavelength_nm": "587.5618"}), phase()),
        "blaze_order": (phase(relief={**RELIEF, "blaze_order": 2}), phase()),
        "levels": (phase(relief={"depth_um": "0.8"}), phase()),
    },
    "sequence": {
        "media": (edited(lambda p: p["optical_models"][0]["model"].update(media=["F2"])), lens()),
        "edge_radius_mm": (edited(lambda p: p["optical_models"][0]["model"].update(edge_radius_mm="12.8")), lens()),
        "edge_half_widths_mm": (edited(lambda p: p["optical_models"][0]["model"].update(edge_half_widths_mm=["10", "7"]),
                                       rectangular()), rectangular()),
        "paraxial": (edited(lambda p: p["optical_models"][0]["model"].update(paraxial=PARAXIAL)), lens()),
    },
    "model": {
        "display_name": (in_model(display_name="Another name"), lens()),
        "frame": (in_model(frame=FRAME), lens()),
        "design_geometry": (in_model(design_geometry={"kind": "BOX", "center_mm": ["0", "0", "2.5"], "status": "DECLARED",
                                                      "half_extents_mm": ["15", "15", "5"]}), lens()),
        "power_ratings": (in_model(power_ratings=[RATING]), lens()),
        "optic_axes": (crystal_plate(), lens()),
    },
    "material": {
        "absorption_coefficient_per_mm": (lens(), in_material(absorption_coefficient_per_mm=None)),
        "material_source": (in_material(material_source={"source": "test data"}), lens()),
        "basis": (lens(), in_material(basis=None)),
        "scattering_coefficient_per_mm": (in_material(scattering_coefficient_per_mm="0.01"), lens()),
        "anisotropy_g": (in_material(scattering_coefficient_per_mm="0.01", anisotropy_g="0.9"), lens()),
        "birefringence": (crystal_plate(), lens()),
        "gradient": (in_material(gradient={"kind": "RADIAL_QUADRATIC", "gradient_constant_per_mm": "0.001"}), lens()),
        "axial_gradient": (in_material(axial_gradient={"kind": "AXIAL_POLYNOMIAL", "index_terms": ["0.001"]}), lens()),
    },
    "member": {"array": (fx.compound_project(), None)},
    "component": {
        "custom_part": (in_component(custom_part={"custom_part_key": "PN-7", "description": "Another text"}), lens()),
        "optical_model_id": (lens(), None),
        "selected_parameters": (in_component(selected_parameters=[
            {"semantic_key": "edge_finish", "value_kind": "DECIMAL", "value": "1"}]), lens()),
        "retained_dofs": (in_component(retained_dofs=[{"axis": "Tz", "control": "MANUAL"}]), lens()),
    },
}
#: Optional fields without a sample: no lens states them, or only a record these Projects cannot hold.
WITHOUT_SAMPLE = {
    "material": {"model_glass",  # tested separately with matching Cauchy dispersion below
                 "index_reference", "bulk_loss", "thermo_optic", "copied_from",  # copied from a catalog release
                 "identity"},  # of catalog materials (test_cad_export_source: the maker)
    "unit": {"ports", "joints"},  # joints: members of plane faces only
    "component": {"product",  # a catalog lens (test_cad_export_source)
                  "source_model", "modulator_pattern",  # of a source, of a modulator
                  "medium"},  # of a source only: the Engine refuses it on a lens (test below)
}


def lowered(document):
    from os_optics_kit.cad import lens_source

    return lens_source._lower(document, None)[0]


def records() -> dict[str, type]:
    """The Engine's record classes, taken from Projects it read."""

    project = lowered(lens())
    model = project.optical_models[0]
    unit = lowered(fx.compound_project()).optical_models[0].model
    found = {"surface": model.model.surfaces[0], "sequence": model.model, "model": model, "member": unit.members[0],
             "unit": unit, "component": project.components[0], "material": project.model_materials[0]}
    if "diffractive" in type(found["surface"]).model_fields:
        structure = lowered(phase()).optical_models[0].model.surfaces[1].diffractive
        found.update(diffractive=structure, relief=structure.relief)
    return {scope: type(record) for scope, record in found.items()}


def selection(document, requested="L1"):
    from os_optics_kit.cad import lens_source

    return lens_source.read_selection(Path("project.json"), [requested], document=document)


HAS_DIFFRACTIVE = HAS_ENGINE and "diffractive" in records()
requires_diffractive = unittest.skipUnless(HAS_DIFFRACTIVE, "the installed Engine has no diffractive surfaces")


@requires_engine
class EveryField(unittest.TestCase):
    def test_every_field_has_a_rule_and_every_optional_one_a_sample(self):
        for scope, record in records().items():
            with self.subTest(scope):
                self.assertEqual(set(record.model_fields) - set(lf.FIELDS[scope]), set())
                optional = {name for name, info in record.model_fields.items() if not info.is_required()
                            and lf.FIELDS[scope][name].handling != lf.LABEL}
                self.assertEqual(optional - set(SAMPLES.get(scope, {})) - WITHOUT_SAMPLE.get(scope, set()), set())

    def test_a_stated_field_is_carried_stated_as_omitted_or_refused(self):
        available = records()
        for scope, fields in SAMPLES.items():
            for name, (document, without) in fields.items():
                if scope not in available or name not in available[scope].model_fields:
                    continue
                with self.subTest(f"{scope}.{name}"):
                    self.check(lf.FIELDS[scope][name], name, document, without, "OBJ/LA" if scope == "member" else "L1")

    def check(self, rule, name, document, without, requested):
        found = selection(document, requested)
        if rule.handling == lf.REFUSED:
            self.assertEqual([p.code for p in found.problems], [rule.text])
            return
        self.assertEqual(found.problems, ())
        [lens_part] = found.parts
        omitted = {o.field: o for o in lens_part.omissions}
        self.assertEqual(name in omitted, rule.handling == lf.STATED)
        plain = None if without is None else selection(without, requested).parts[0]
        if rule.handling == lf.STATED:
            self.assertEqual((omitted[name].message, omitted[name].drawn), (rule.text, rule.drawn))
            assert plain is not None
            self.assertNotIn(name, {o.field for o in plain.omissions})
            notes = ls.drawing_tables(lens_part, ls.resolve(lens_part, None))["notes"]
            self.assertEqual(any(f": {name} is not in these files" in note for note in notes), rule.drawn)
        elif plain is not None:
            self.assertNotEqual(replace(lens_part, omissions=()), replace(plain, omissions=()))

    def test_every_field_the_part_is_made_from_changes_its_part_id(self):
        for scope in ("surface", "diffractive", "relief", "sequence"):
            for name, (document, without) in SAMPLES[scope].items():
                if (lf.FIELDS[scope][name].handling != lf.CARRIED or name == "ideal_efficiency"  # of the simulation only
                        or (not HAS_DIFFRACTIVE and (scope in ("diffractive", "relief") or name == "diffractive"))):
                    continue
                with self.subTest(f"{scope}.{name}"):
                    self.assertNotEqual(selection(document).parts[0].part_id, selection(without).parts[0].part_id)

    def test_model_glass_is_not_a_grade(self):
        if "model_glass" not in records()["material"].model_fields:
            self.skipTest("the installed Engine has no model glass")
        from os_optics.prescription import import_prescription

        imported = import_prescription("""#! format = csv-surface-table/1
surface,radius,thickness,material,semi_diameter,stop
OBJ,inf,inf,,,
1,50,4,LAB,5,yes
2,-50,45,,5,
IMA,,,,,
[materials]
name,kind,nd,vd,index_reference,min_nm,max_nm
LAB,CAUCHY_ND_VD,1.52,60,AIR,390,710
""", glass_source="inline")
        material, = imported.as_dict()["model_materials"]
        project = lens()
        project["model_materials"] = [material]
        project["optical_models"][0]["model"]["media"] = [material["material_id"]]
        self.check(lf.FIELDS["material"]["model_glass"], "model_glass", project, lens(), "L1")

    def test_a_lens_cannot_state_the_medium_a_source_starts_in(self):
        """``medium`` has no sample on a lens: the Engine refuses the Project, so no lens part ever carries one."""
        if "medium" not in records()["component"].model_fields:
            self.skipTest("the installed Engine has no component medium")
        with self.assertRaises(wc.WorkflowError) as caught:
            selection(in_component(medium="N-BK7"))
        self.assertIn("PROJECT_INVALID", str(caught.exception))

    def test_a_reflecting_surface_is_refused(self):
        found = selection(lens(traced="REFLECTED"))
        self.assertEqual([p.code for p in found.problems], [lf.FIELDS["surface"]["traced"].text])

    def test_only_an_outer_body_other_than_the_outline_is_an_omission(self):
        def cylinder(diameter="25.4", z_max="5"):
            return in_model(design_geometry={"kind": "CYLINDER", "diameter_mm": diameter, "z_min_mm": "0",
                                             "z_max_mm": z_max, "status": "DECLARED"})

        def box(*half, centre=("0", "0", "2")):
            body = {"kind": "BOX", "center_mm": list(centre), "half_extents_mm": list(half), "status": "DECLARED"}
            return edited(lambda p: p["optical_models"][0].update(design_geometry=body), rectangular())

        for name, document, omitted in (
                ("round", cylinder(), False), ("wider", cylinder("30"), True), ("longer", cylinder(z_max="12"), True),
                ("rectangular", box("10", "6", "2"), False), ("wider box", box("12", "6", "2"), True),
                ("longer box", box("10", "6", "9"), True)):
            with self.subTest(name):
                [lens_part] = selection(document).parts
                self.assertEqual("design_geometry" in {o.field for o in lens_part.omissions}, omitted)

    def test_a_field_of_a_newer_engine_is_never_dropped_in_silence(self):
        document = SAMPLES["surface"]["scatter"][0]
        rules = {**lf.FIELDS, "surface": {k: v for k, v in lf.FIELDS["surface"].items() if k != "scatter"}}
        with mock.patch.object(lf, "FIELDS", rules):
            found = selection(document)
            [problem] = found.problems
            self.assertEqual((problem.code, problem.surface_id, problem.details), ("FIELD_UNSUPPORTED", "S2",
                                                                                   {"field": "scatter"}))
            [body] = found.bodies  # its gap to a neighbour is not measured at that face either
            self.assertEqual((body.front.problem, body.back.problem), (None, "FIELD_UNSUPPORTED"))
            self.assertEqual(selection(lens()).problems, ())
        rules = {**lf.FIELDS, "model": {k: v for k, v in lf.FIELDS["model"].items() if k != "power_ratings"}}
        with mock.patch.object(lf, "FIELDS", rules):
            [lens_part] = selection(SAMPLES["model"]["power_ratings"][0]).parts
            self.assertTrue(next(o for o in lens_part.omissions if o.field == "power_ratings").drawn)


# ------------------------------------------------------------------------------------- the drawing's texts (no Engine)

def diffractive_part(**changes) -> lm.LensPart:
    structure = lm.Diffractive(**{"normalization_radius_text": "10", "coefficients_text": ("-300", "0.00012"), "order": 1,
                                  "depth_um_text": "0.8", "levels": 8, **changes})
    return part(back=surface("S2", lm.BACK, 5.0, "-50", clear_aperture=circle("10"), diffractive=structure))


class DiffractiveTexts(unittest.TestCase):
    def tables(self, lens_part, tolerance="depth ±5 %, zone radii ±2 µm"):
        defaults = complete_defaults()
        defaults["surfaces"]["*"]["diffractive_tolerance"] = tolerance
        return ls.drawing_tables(lens_part, ls.resolve(lens_part, load(spec_document(defaults=defaults))))

    def test_another_structure_is_another_part(self):
        parts = [diffractive_part(), diffractive_part(coefficients_text=("-301", "0.00012")), diffractive_part(order=-1),
                 diffractive_part(depth_um_text="0.9"), diffractive_part(levels=4), part()]
        self.assertEqual(len({p.part_id for p in parts}), len(parts))
        self.assertEqual(diffractive_part(depth_um_text="0.80").part_id, parts[0].part_id)

    def test_the_table_states_what_the_project_does(self):
        tables = self.tables(diffractive_part())
        [table] = tables["diffractive_tables"]
        self.assertEqual((table["surface_id"], table["equation"]), ("S2", "φ(r) = C1·(r/r0)^2 + C2·(r/r0)^4"))
        rows = {row[0]: row[1] for row in table["rows"]}
        self.assertEqual((rows["r0"], rows["C1"], rows["C2"]), ("10", "-300", "1.2E-4"))
        self.assertTrue(rows["m"].startswith("1,") and rows["h"].startswith("0.8,") and rows["b"].startswith("+,"))
        self.assertEqual(rows["Levels"], "8, equal steps of h/8 = 0.1 µm; deepest etch 7·h/8 = 0.7 µm")
        self.assertIn("the STEP solid show its base surface only", "\n".join(tables["notes"]))
        iso = {row[0]: row[1:] for row in tables["iso_table"]["rows"]}
        self.assertEqual(iso["Diffractive tolerances"], ["-", "", "depth ±5 %, zone radii ±2 µm"])
        self.assertEqual(tables["missing"], [])
        for text in [table["equation"], *(cell for row in table["rows"] for cell in row), *tables["notes"]]:
            self.assertEqual(ls.printable(text), text)

    def test_a_depth_no_decimal_divides_is_not_rounded(self):
        [table] = self.tables(diffractive_part(levels=3))["diffractive_tables"]
        self.assertEqual(dict(row[:2] for row in table["rows"])["Levels"], "3, equal steps of h/3; deepest etch 2·h/3")

    def test_a_design_wavelength_and_a_blazed_order(self):
        [table] = self.tables(diffractive_part(depth_um_text=None, design_wavelength_nm_text="550", blaze_order=-2,
                                               levels=None))["diffractive_tables"]
        rows = dict(row[:2] for row in table["rows"])
        self.assertTrue(rows["λ0"].startswith("550 in vacuum"))
        self.assertEqual((rows["b"], rows["Levels"]), ("-2, blazed order", "none: a continuous slope"))
        self.assertNotIn("h", rows)

    def test_what_a_production_drawing_needs(self):
        lens_part = diffractive_part(depth_um_text=None, levels=None)
        spec = ls.resolve(lens_part, load(spec_document(defaults=complete_defaults())))
        self.assertEqual(spec.missing, ("surfaces.S2.diffractive_relief", "surfaces.S2.diffractive_tolerance"))
        tables = ls.drawing_tables(lens_part, spec)
        self.assertIn("missing in the Project", tables["missing"][0])
        self.assertIn(["Relief", "missing: the Project states no depth", "-"], tables["diffractive_tables"][0]["rows"])

    def test_a_tolerance_for_a_surface_without_a_structure(self):
        document = spec_document(parts={"L1": {"surfaces": {"S1": {"diffractive_tolerance": "depth ±5 %"}}}})
        with self.assertRaises(wc.WorkflowError) as caught:
            ls.resolve(diffractive_part(), load(document))
        self.assertEqual(caught.exception.details["field"], "parts.L1.surfaces.S1.diffractive_tolerance")


# --------------------------------------------------------------------------------------------- the commands

def with_tolerance(text="depth ±5 %, zone radii ±2 µm") -> dict:
    own = SPEC["parts"]["L1"]
    return {**SPEC, "parts": {"L1": {**own, "surfaces": {**own["surfaces"], "S2": {"diffractive_tolerance": text}}}}}


@requires_diffractive
class DiffractiveCommands(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        self.plain = write(self.tmp / "plain.json", lens())
        self.relief = write(self.tmp / "relief.json", phase())

    def export(self, project, spec=None, out="out"):
        argv = ["export", str(project), "--lens", "L1", "--out", str(self.tmp / out)]
        if spec is not None:
            argv += ["--spec", str(write(self.tmp / f"{out}-spec.json", spec))]
        code, summary, err = cad_main(argv)
        self.assertIsNotNone(summary, err)
        return code, summary, json.loads((self.tmp / out / "export.json").read_text(encoding="utf-8"))["elements"][0]

    @requires_cad
    def test_every_file_of_the_part_says_so(self):
        import ezdxf

        code, summary, entry = self.export(self.relief, with_tolerance())
        self.assertEqual((code, summary["status"]), (0, "EXPORTED"))
        self.assertEqual(summary["elements"][0]["not_in_solid"], ["S2.diffractive"])
        stated = entry["geometry"]["surfaces"][1]["diffractive"]
        self.assertEqual(stated, {**PHASE, "in_solid": False})
        self.assertNotIn("diffractive", entry["geometry"]["surfaces"][0])
        out = self.tmp / "out"
        dxf = [e.plain_text() for e in ezdxf.readfile(out / "OSK-1001.dxf").modelspace()
               if e.dxftype() in ("TEXT", "MTEXT")]
        for texts in (pdf_texts((out / "OSK-1001.pdf").read_bytes()), dxf):
            joined = "\n".join(texts)
            for expected in ("Diffractive structure S2", "-300", "8, equal steps of h/8 = 0.1 µm", "base surface only"):
                self.assertIn(expected, joined)
        step = (out / "OSK-1001.step").read_text(encoding="ascii")
        self.assertIn("base surface only", " ".join(step.split()))
        self.assertIn("SPHERICAL_SURFACE", step)

        self.export(self.plain, {**SPEC, "parts": {"L1": SPEC["parts"]["L1"]}}, out="plain")
        self.assertNotIn("base surface only", " ".join((self.tmp / "plain" / "OSK-1001.step").read_text("ascii").split()))

    @requires_cad
    def test_without_its_tolerances_or_its_relief_the_part_is_a_draft(self):
        own = {**SPEC, "parts": {"L1": SPEC["parts"]["L1"]}}
        code, summary, entry = self.export(self.relief, own)
        self.assertEqual((code, summary["status"], entry["specification"]["missing"]),
                         (2, "QUOTATION_DRAFT", ["surfaces.S2.diffractive_tolerance"]))
        project = write(self.tmp / "no-relief.json", phase(relief=None, ideal_efficiency=True))
        code, summary, entry = self.export(project, with_tolerance(), out="no-relief")
        self.assertEqual((code, entry["specification"]["missing"]), (2, ["surfaces.S2.diffractive_relief"]))

    def test_dfx_says_that_it_measures_the_base_surface(self):
        from os_optics_kit import dfx_tool

        for project, said in ((self.plain, False), (self.relief, True)):
            out = self.tmp / f"dfx-{project.stem}"
            code, reply, err = invoke(dfx_tool.main, ["check", str(project), "--out", str(out)])
            self.assertEqual(code, 0, err)
            self.assertEqual(any("L1 S2: the rows measure the base surface" in n for n in reply["notices"]), said)
            self.assertEqual("L1 S2: the rows measure the base surface" in (out / "dfx.md").read_text("utf-8"), said)

    def compare(self, source, reopened):
        from os_optics_kit import cli

        code, reply, err = invoke(cli.main, ["export", "compare", str(source), str(reopened), "--lens", "L1", "--out",
                                             str(self.tmp / "compare"), "--overwrite"])
        self.assertIsNotNone(reply, err)
        report = json.loads((self.tmp / "compare" / "comparison.json").read_text(encoding="utf-8"))
        return code, {f["field"]: f["status"] for f in report["findings"] if f["group"] == "diffractive"}

    def test_compare_finds_a_lost_or_changed_structure(self):
        def other(**changes):
            return write(self.tmp / "other.json", phase(**changes))

        self.assertEqual(self.compare(self.relief, self.plain), (1, {"diffractive": "DIFFERENT"}))
        self.assertEqual(self.compare(self.relief, self.relief), (0, {}))
        # the same phase about another radius: -300 (r/10)^2 = -75 (r/5)^2
        self.assertEqual(self.compare(self.relief, other(normalization_radius_mm="5", coefficients_rad=["-75"])), (0, {}))
        self.assertEqual(self.compare(self.relief, other(coefficients_rad=["-301"])), (1, {"phase_r2": "DIFFERENT"}))
        self.assertEqual(self.compare(self.relief, other(order=2)), (1, {"diffraction_order": "DIFFERENT"}))
        self.assertEqual(self.compare(self.relief, other(relief={"depth_um": "0.9", "levels": 8})),
                         (1, {"relief_depth_um": "DIFFERENT"}))
        self.assertEqual(self.compare(self.relief, other(relief=None)),
                         (2, {"relief_depth_um": "NOT_COMPARED", "relief_levels": "NOT_COMPARED"}))

    def test_the_manufacturing_table_lists_it(self):
        from os_optics_kit import cli
        from os_optics_kit import export_manufacturing as em

        headers = {}
        for project in (self.plain, self.relief):
            out = self.tmp / f"table-{project.stem}"
            code, reply, err = invoke(cli.main, ["export", "manufacturing", str(project), "--out", str(out)])
            self.assertEqual((code, err), (0, ""))
            with open(out / em.CSV_NAME, encoding="utf-8", newline="") as stream:
                [row] = csv.DictReader(stream)
            headers[project.stem] = tuple(row)
        self.assertEqual(headers["plain"], em.COLUMNS)
        self.assertEqual(headers["relief"], em.COLUMNS + em.DIFFRACTIVE_COLUMNS)
        self.assertIn("coefficients_rad=-300", row["back_diffractive"])
        self.assertIn("depth_um=0.8", row["back_diffractive_relief"])
        self.assertEqual(row["front_diffractive"], "")
        element = json.loads((out / em.JSON_NAME).read_text(encoding="utf-8"))["elements"][0]
        self.assertIn("surfaces.S2.diffractive_tolerance", element["missing_required"])
        self.assertIn("DIFFRACTIVE_BASE_SURFACE", reply["degraded"])


if __name__ == "__main__":
    unittest.main()
