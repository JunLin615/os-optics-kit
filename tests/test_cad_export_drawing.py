"""The lens part drawing (``cad.lens_drawing``, ``cad.drawing_pdf``, ``cad.drawing_dxf``).

Parts and specs are built by hand here (the ``lens_model`` records), with a hand-written tables dict of the shape
``lens_spec.drawing_tables`` returns. The drawing model, its layout checks and the PDF writer are pure Python and run
everywhere; the DXF tests need ezdxf (a dependency of the Kit, absent in the ``--no-deps`` unit job), and are skipped
without it unless ``OS_OPTICS_KIT_REQUIRE_CAD=1``. The end-to-end test reads the Engine fixtures of
``tests/lens_export_fixtures.py`` (``requires_engine``).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from importlib.util import find_spec
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

from os_optics_kit.cad import drawing_pdf, lens_drawing as ld
from os_optics_kit.cad.lens_model import (BACK, CIRCLE, FRONT, RECTANGLE, Chamfer, Coating, LensPart, LensSurface,
                                          Material, Outline, PartSource, PartSpec, SurfaceSpec, Tolerance)
from tests.workflow_fixtures import ROOT, TempDir, requires_engine

HAS_EZDXF = find_spec("ezdxf") is not None
requires_ezdxf = unittest.skipUnless(HAS_EZDXF or os.environ.get("OS_OPTICS_KIT_REQUIRE_CAD") == "1",
                                     "ezdxf is not installed: python -m pip install os-optics-kit")
CONTEXT = ld.DrawingContext(project_name="bench.json", project_sha256="0123456789abcdef" * 4, kit_version="0.6.0",
                            engine_version="0.15.0")


# ------------------------------------------------------------------------------------------------------------ parts


def circle(diameter: str) -> Outline:
    half = str(Decimal(diameter) / 2)
    return Outline(CIRCLE, (float(half), float(half)), (half, half))


def rectangle(width: str, height: str) -> Outline:
    hx, hy = str(Decimal(width) / 2), str(Decimal(height) / 2)
    return Outline(RECTANGLE, (float(hx), float(hy)), (hx, hy))


def lens(element_id: str, front: LensSurface, back: LensSurface, ct: str, outline: Outline, *,
         material: str = "N-BK7", group: tuple[str, ...] = ()) -> LensPart:
    return LensPart(element_id=element_id, source=PartSource(component_id=element_id.split(":")[0], member_id=None,
                                                             kind="DECLARED", model_id=f"m-{element_id}"),
                    material=Material(material, maker="SCHOTT"), outline=outline, front=front, back=back,
                    centre_thickness_text=ct, group=group)


def biconvex() -> LensPart:
    return lens("L1", LensSurface("S1", FRONT, 0.0, radius_text="50", clear_aperture=circle("22")),
                LensSurface("S2", BACK, 5.0, radius_text="-50", clear_aperture=circle("22")), "5", circle("25.4"))


def meniscus_annulus() -> LensPart:
    """A positive meniscus whose front is held flat beyond its own edge (Ø18) out to the outline (Ø25)."""

    return lens("L2", LensSurface("S1", FRONT, 0.0, radius_text="20", clear_aperture=circle("16"), edge=circle("18")),
                LensSurface("S2", BACK, 4.0, radius_text="30", clear_aperture=circle("22")), "4", circle("25"))


def asphere() -> LensPart:
    return lens("L3", LensSurface("S1", FRONT, 0.0, radius_text="15.5", conic_text="-0.8",
                                  coefficients_text=("0.000012", "-0.000000034"), clear_aperture=circle("18"),
                                  coating=Coating("AR-VIS", "ANTI_REFLECTION", "Visible AR")),
                LensSurface("S2", BACK, 6.0, clear_aperture=circle("18")), "6", circle("20"))


def cemented() -> LensPart:
    """The second element of a cemented doublet: a concave front (the cemented surface) and a long radius."""

    return lens("D1:G2", LensSurface("S2", FRONT, 0.0, radius_text="-25", clear_aperture=circle("23")),
                LensSurface("S3", BACK, 2.5, radius_text="-80.123456789", clear_aperture=circle("23")), "2.5",
                circle("25"), material="N-SF5", group=("D1:G1",))


def cylindrical() -> LensPart:
    """A rectangular plano-convex cylindrical lens, straight along X (curved in the YZ section)."""

    return lens("C1", LensSurface("S1", FRONT, 0.0, radius_text="25.84", cylinder_axis="X",
                                  clear_aperture=rectangle("18", "10")),
                LensSurface("S2", BACK, 4.0, clear_aperture=rectangle("18", "10")), "4", rectangle("20", "12"))


def tiny() -> LensPart:
    """A biconcave lens of 0.67 mm with own edges: on both sides its dimension texts are far longer than the part, and
    the inner ones move past the extension lines of the outer ones."""

    ca, edge = circle("0.3640527384996"), circle("0.4640527384996")
    return lens("L7", LensSurface("S1", FRONT, 0.0, radius_text="-1.1234567890123", clear_aperture=ca, edge=edge),
                LensSurface("S2", BACK, 0.3, radius_text="1.1234567890123", clear_aperture=ca, edge=edge), "0.3",
                circle("0.6684111925052"))


PARTS = {"biconvex": biconvex, "meniscus": meniscus_annulus, "asphere": asphere, "cemented": cemented,
         "cylindrical": cylindrical, "tiny": tiny}


def complete_spec(part: LensPart, *, chamfer: bool = True) -> PartSpec:
    surfaces = {s.surface_id: SurfaceSpec(radius_tolerance=None if s.is_plane else Tolerance("0.1", "0.1"),
                                          form="3/ 2(0.5)", imperfections="5/ 3×0.16; L2×0.004",
                                          coating="λ/4 MgF2" if s.role == FRONT else None,
                                          chamfer=Chamfer("0.3", "45", Tolerance("0.1", "0.1")) if chamfer else None)
                for s in part.surfaces}
    return PartSpec(element_id=part.element_id, part_number=f"OSK-{part.element_id.replace(':', '-')}", revision="B",
                    material_designation="N-BK7 (SCHOTT)", stress_birefringence="0/ 20", bubbles="1/ 2×0.1",
                    inhomogeneity="2/ 1;1", centering="4/ 3'", centre_thickness_tolerance=Tolerance("0.1", "0.1"),
                    outline_tolerance=Tolerance("0", "0.05"), surfaces=surfaces)


def draft_spec(part: LensPart) -> PartSpec:
    missing = ["outline_tolerance", "centre_thickness_tolerance", "centering"]
    for s in part.surfaces:
        missing += [f"surfaces.{s.surface_id}.form", f"surfaces.{s.surface_id}.imperfections"]
        if not s.is_plane:
            missing.append(f"surfaces.{s.surface_id}.radius_tolerance")
    return PartSpec(element_id=part.element_id, part_number=part.element_id.replace(":", "-"), missing=tuple(missing))


def tables_for(part: LensPart, spec: PartSpec) -> dict:
    """A tables dict of the documented ``drawing_tables`` shape."""

    def value(surface: LensSurface, name: str) -> str:
        v = getattr(spec.surface(surface.surface_id), name)
        return "-" if v is None else (v if isinstance(v, str) else v.text())

    def radius(surface: LensSurface) -> str:
        return "PL (R ∞)" if surface.is_plane else f"R {surface.radius_text.lstrip('-')} {surface.convexity}"

    f, b = part.front, part.back
    rows = [["R", radius(f), "", radius(b)], ["Øe", "Ø22", "", "Ø22"],
            ["Protective chamfer", value(f, "chamfer"), "", value(b, "chamfer")],
            ["Coating", value(f, "coating"), "", value(b, "coating")],
            ["3/ Surface form", value(f, "form"), "", value(b, "form")],
            ["4/ Centering", spec.centering or "-", "", spec.centering or "-"],
            ["5/ Surface imperfections", value(f, "imperfections"), "", value(b, "imperfections")],
            ["Material", "", spec.material_designation or part.material.material_id, ""],
            ["0/ Stress birefringence", "", spec.stress_birefringence or "-", ""],
            ["1/ Bubbles and inclusions", "", spec.bubbles or "-", ""],
            ["2/ Inhomogeneity and striae", "", spec.inhomogeneity or "-", ""]]
    aspheres = [{"surface_id": s.surface_id, "title": f"Asphere {s.surface_id} (ISO 10110-12)",
                 "equation": "z(h) = h²/(R·(1 + sqrt(1 - (1 + k)·h²/R²))) + A4·h^4 + A6·h^6",
                 "rows": [["R", s.radius_text, "mm"], ["k", s.conic_text, "-"]]
                 + [[f"A{4 + 2 * i}", c, f"mm^-{3 + 2 * i}"] for i, c in enumerate(s.coefficients_text)]}
                for s in part.surfaces if s.is_aspheric]
    notes = ["Dimensions in mm. Drawing indications per ISO 10110.",
             f"Surfaces are numbered along the model axis: {f.surface_id} (left)"]
    return {"iso_table": {"columns": [f"Left surface {f.surface_id}", "Material", f"Right surface {b.surface_id}"],
                          "rows": rows},
            "asphere_tables": aspheres, "notes": notes, "missing": [f"{m}: required" for m in spec.missing]}


def drawn(name: str, kind: str = "complete") -> tuple[LensPart, PartSpec, dict]:
    part = PARTS[name]()
    spec = complete_spec(part) if kind == "complete" else draft_spec(part)
    return part, spec, tables_for(part, spec)


def by_feature(annotations) -> dict:
    return {a.feature: a for a in annotations}


def all_annotations(sheet: ld.Sheet) -> list[ld.Annotation]:
    return [a for v in sheet.views for a in v.annotations]


def sheet_texts(sheet: ld.Sheet) -> list[str]:
    texts = [i.text for i in sheet.items if isinstance(i, ld.Text)]
    texts += [i.text for i in sheet.underlay if isinstance(i, ld.Text)]
    return texts + [a.label.text for a in all_annotations(sheet)]


# ------------------------------------------------------------------------------------------------------------ tests


class NumberRuleTests(unittest.TestCase):
    def test_exact_text_is_kept_up_to_four_decimals(self):
        self.assertEqual(ld.drawing_number("50"), "50")
        self.assertEqual(ld.drawing_number("12.7"), "12.7")
        self.assertEqual(ld.drawing_number("1.50"), "1.5")
        self.assertEqual(ld.drawing_number("0.0005"), "0.0005")
        self.assertEqual(ld.drawing_number("-80.1234"), "-80.1234")

    def test_more_decimals_are_rounded_half_up(self):
        self.assertEqual(ld.drawing_number("80.123456789"), "80.1235")
        self.assertEqual(ld.drawing_number("1.00005"), "1.0001")
        self.assertEqual(ld.drawing_number("2.99999"), "3")
        self.assertEqual(ld.drawing_number(2 * 12.7), "25.4")
        self.assertEqual(ld.drawing_number(1.7204221), "1.7204")
        self.assertEqual(ld.drawing_number("1E-6"), "0")

    def test_the_rule_is_stated(self):
        self.assertIn(str(ld.MAX_DECIMALS), ld.ROUNDING_RULE)
        self.assertIn("never rounded", ld.ROUNDING_RULE)

    def test_model_values_are_exact(self):
        self.assertEqual(ld.exact_number("5.000049"), "5.000049")
        self.assertEqual(ld.exact_number("10.3826200348"), "10.3826200348")
        self.assertEqual(ld.exact_number("1.50"), "1.5")
        self.assertEqual(ld.exact_number("2E-6"), "0.000002")
        self.assertEqual(ld.exact_number(Decimal("12.700005") * 2), "25.40001")

    def test_limits_are_exact(self):
        self.assertEqual(ld.limits("5.000049", Tolerance("0.00001", "0.00001")),
                         {"lower": "5.000039", "upper": "5.000059"})
        self.assertEqual(ld.limits("25.40001", Tolerance("0", "0.00002")), {"lower": "25.39999", "upper": "25.40001"})
        self.assertEqual(ld.limits("50", Tolerance("0.2", "0.1", unit="%")), {"lower": "49.95", "upper": "50.1"})
        self.assertIsNone(ld.limits("45", Tolerance("30", "30", unit="arcmin")))


class PdfWriterTests(unittest.TestCase):
    def test_text_metrics_are_helvetica(self):
        # Helvetica: "0" is 556/1000 em, "Ø" 778; a text of capital height h is set at h / 0.718
        self.assertAlmostEqual(drawing_pdf.text_width("0", 0.718), 0.556)
        self.assertAlmostEqual(drawing_pdf.text_width("Ø", 0.718), 0.778)
        self.assertAlmostEqual(drawing_pdf.text_width("λ", 0.718), 0.549)
        self.assertGreater(drawing_pdf.text_width("W", 2.5, bold=True), drawing_pdf.text_width("i", 2.5))

    def test_printable_characters(self):
        for ch in "AzØ±°µ×²·λΩ∞≤√":
            self.assertTrue(drawing_pdf.can_print(ch), ch)
        self.assertEqual(drawing_pdf.printable("投影 Ø\n"), "?? Ø ")

    def test_page_is_deterministic_and_well_formed(self):
        def page() -> bytes:
            canvas = drawing_pdf.PdfCanvas(420.0, 297.0)
            canvas.polyline([(10, 10), (100, 10), (100, 50)], width=0.5, dash=(8, 1.5, 1, 1.5))
            canvas.arc((50, 50), 20, 150, 210, width=0.5)
            canvas.hatch([(10, 10), (40, 10), (40, 40)], angle_deg=45, spacing=2, width=0.18)
            canvas.fill([(0, 0), (3, 0.5), (3, -0.5)])
            canvas.text((20, 20), "Ø25 ±0.05 (a\\b) λ/4", height=2.5, rotation=90.0, align="center")
            return canvas.to_bytes(title="P-1")

        data = page()
        self.assertEqual(data, page())
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertNotIn(b"/CreationDate", data)
        self.assertNotIn(b"/ID", data)
        self.assertIn(b"/BaseFont /Helvetica /Encoding /WinAnsiEncoding", data)
        self.assertIn(b"/BaseFont /Symbol", data)
        self.assertIn(b"(\\330" + b"25 \\261" + b"0.05 \\(a\\\\b\\) ) Tj", data)
        # the cross-reference table points at the objects
        xref = int(data.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
        offsets = [int(line[:10]) for line in data[xref:].split(b"\n")[3:11]]
        for number, offset in enumerate(offsets, start=1):
            self.assertTrue(data[offset:].startswith(f"{number} 0 obj".encode()), number)


class LayoutTests(unittest.TestCase):
    def layout(self, name: str, kind: str = "complete") -> tuple[LensPart, PartSpec, ld.Sheet]:
        part, spec, tables = drawn(name, kind)
        return part, spec, ld.layout(part, spec, tables, CONTEXT)

    def test_every_sample_is_legible(self):
        for name in PARTS:
            for kind in ("complete", "draft"):
                with self.subTest(part=name, spec=kind):
                    part, _, sheet = self.layout(name, kind)
                    self.assertEqual(ld.layout_problems(sheet), [])
                    self.assertIn(sheet.scale_text, {f"{a}:{b}" for a, b in ld.SCALES})
                    texts = [i for i in sheet.items if isinstance(i, ld.Text)]
                    self.assertTrue(all(t.height >= ld.TEXT_HEIGHT for t in texts))
                    titles = [t for t in texts if t.text.startswith("SECTION ")]
                    self.assertEqual(len(titles), 1 if part.rotational else 2)
                    self.assertTrue(all(t.height >= ld.TITLE_HEIGHT for t in titles))

    def test_a_crowded_sheet_reports_overlaps(self):
        part, _, sheet = self.layout("biconvex")
        label = all_annotations(sheet)[0].label
        crowded = ld.Sheet(sheet.width, sheet.height, sheet.title, sheet.scale, sheet.scale_text, sheet.views,
                           sheet.items + (ld.Text(label.position, "overlap", 2.0, "TEXT"),), sheet.underlay,
                           sheet.regions, sheet.draft)
        problems = ld.layout_problems(crowded)
        self.assertTrue(any("overlaps text" in p for p in problems), problems)
        self.assertTrue(any("2.0 mm high" in p for p in problems), problems)

    def test_production_and_draft_status(self):
        _, _, production = self.layout("biconvex")
        self.assertFalse(production.draft)
        self.assertEqual(production.underlay, ())
        self.assertIn("PRODUCTION", sheet_texts(production))
        self.assertNotIn("missing", {r.name for r in production.regions})
        _, spec, draft = self.layout("biconvex", "draft")
        self.assertTrue(draft.draft)
        texts = sheet_texts(draft)
        self.assertIn(ld.DRAFT_STATUS, texts)
        self.assertIn("QUOTATION DRAFT", texts)
        self.assertIn("NOT FOR PRODUCTION", texts)
        self.assertIn("MISSING PRODUCTION DATA", texts)
        self.assertIn("missing", {r.name for r in draft.regions})
        for path in spec.missing:
            self.assertTrue(any(path in t for t in texts), path)

    def test_title_block(self):
        part, spec, sheet = self.layout("cemented")
        texts = sheet_texts(sheet)
        for expected in ("OSK-D1-G2", "D1:G2", "B", "N-BK7 (SCHOTT)", "A3", "mm", "ISO 10110", "5:1",
                         "bench.json (sha256 0123456789ab)", "os-optics-kit 0.6.0, os-optics 0.15.0",
                         "Lens element D1:G2"):
            self.assertIn(expected, texts if expected != "5:1" else texts + [sheet.scale_text])

    def test_dimension_texts_and_callouts(self):
        part, spec, sheet = self.layout("biconvex")
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["outline_diameter"].text, "Ø25.4 +0/-0.05")
        self.assertEqual(dims["centre_thickness"].text, "5 ±0.1")
        self.assertEqual(dims["clear_aperture:S1"].text, "Øe 22")
        self.assertEqual(dims["radius:S1"].text, "S1  R 50 ±0.1 CX")
        self.assertEqual(dims["radius:S2"].text, "S2  R 50 ±0.1 CX")
        self.assertEqual(dims["chamfer:S1"].text, "S1  chamfer 0.3 ±0.1 × 45°")
        et = part.edge_thickness_mm()
        self.assertEqual(dims["edge_thickness"].text, f"({ld.drawing_number(et)})")
        callouts = {c["feature"]: c for c in sheet.callouts}
        self.assertEqual(set(callouts), set(dims))
        self.assertEqual(callouts["outline_diameter"], {"feature": "outline_diameter", "text": "Ø25.4 +0/-0.05",
                                                        "value_mm": 25.4, "nominal": "25.4", "tolerance": "+0/-0.05",
                                                        "limits_mm": {"lower": "25.35", "upper": "25.4"}})
        self.assertEqual(callouts["centre_thickness"]["limits_mm"], {"lower": "4.9", "upper": "5.1"})
        self.assertNotIn("limits_mm", callouts["clear_aperture:S2"])
        self.assertEqual(callouts["clear_aperture:S2"]["tolerance"], None)
        self.assertAlmostEqual(callouts["edge_thickness"]["value_mm"], et, places=9)
        self.assertIsNone(callouts["edge_thickness"]["nominal"])  # computed and rounded: no model nominal
        self.assertEqual(callouts["radius:S1"]["value_mm"], 50.0)
        # every printed callout text is a text of the drawing
        texts = sheet_texts(sheet)
        for callout in sheet.callouts:
            self.assertIn(callout["text"], texts)

    def test_dimensions_attach_to_their_features(self):
        for name in PARTS:
            part, _, sheet = self.layout(name)
            for view in sheet.views:
                for a in view.annotations:
                    if a.kind != "LINEAR":
                        continue
                    with self.subTest(part=name, feature=a.feature):
                        measured = abs(a.p1[1] - a.p2[1]) if a.direction == "V" else abs(a.p1[0] - a.p2[0])
                        self.assertAlmostEqual(measured, a.value_mm, places=6)
                        if a.feature.startswith("edge_thickness"):  # the computed reference value: rounded
                            self.assertEqual(ld.drawing_number(measured), a.nominal)
                        else:  # a value the model states: exact
                            self.assertAlmostEqual(float(Decimal(a.nominal)), measured, places=9)
                            exact = ld.exact_nominals(part, view.plane).get(a.feature)
                            if a.tolerance is not None:
                                self.assertEqual(Decimal(a.nominal), exact)
                        for u, v in (a.p1, a.p2):
                            point = (v, 0.0) if view.plane == "XZ" else (0.0, v)
                            on_surface = [s.z(*point) for s in part.surfaces]
                            self.assertTrue(any(z is not None and abs(z - u) < 1e-9 for z in on_surface),
                                            (a.feature, u, v, on_surface))

    def test_flat_annulus_and_meniscus(self):
        part, _, sheet = self.layout("meniscus")
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["edge_diameter:S1"].text, "(Ø18)")
        self.assertEqual(dims["radius:S2"].text, "S2  R 30 ±0.1 CC")
        # the front profile is an arc of R 20 within the edge, then flat (a line parallel to the transverse axis)
        geometry = sheet.views[0].geometry
        arcs = [g for g in geometry if isinstance(g, ld.Arc)]
        self.assertEqual(sorted(a.radius for a in arcs), [20.0, 30.0])
        z_rim = part.front.z(9.0, 0.0)
        flats = [g for g in geometry if isinstance(g, ld.Polyline) and len(g.points) == 2
                 and g.points[0][0] == g.points[1][0] == z_rim]
        self.assertEqual(len(flats), 2)

    def test_asphere_and_exact_radius(self):
        _, _, sheet = self.layout("asphere")
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["radius:S1"].text, "S1  R 15.5 ±0.1 CX ASPH")
        self.assertEqual(dims["radius:S2"].text, "S2  PL")
        self.assertIsNone(dims["radius:S2"].value_mm)
        self.assertIn("asphere:S1", {r.name for r in sheet.regions})
        self.assertIn("0.000012", sheet_texts(sheet))
        _, _, sheet = self.layout("cemented")
        # a toleranced radius prints the model's every decimal: rounded, its limits would not hold the solid's radius
        radius = by_feature(all_annotations(sheet))["radius:S3"]
        self.assertEqual(radius.text, "S3  R 80.123456789 ±0.1 CX")
        self.assertEqual(radius.callout()["limits_mm"], {"lower": "80.023456789", "upper": "80.223456789"})

    def test_toleranced_nominals_are_the_models(self):
        """Centre thickness, outline and radius print every decimal the model states, with asymmetric tolerances
        too; the limits hold the nominal."""

        part = lens("L9", LensSurface("S1", FRONT, 0.0, radius_text="50.00004", clear_aperture=circle("22")),
                    LensSurface("S2", BACK, 5.000049, radius_text="-61.0000051", clear_aperture=circle("22")),
                    "5.000049", circle("25.40001"))
        spec = complete_spec(part)
        surfaces = dict(spec.surfaces)
        surfaces["S1"] = SurfaceSpec(radius_tolerance=Tolerance("0.001", "0.0005"), form="3/ 2(0.5)",
                                     imperfections="5/ 3×0.16")
        surfaces["S2"] = SurfaceSpec(radius_tolerance=Tolerance("0.2", "0.1", unit="%"), form="3/ 2(0.5)",
                                     imperfections="5/ 3×0.16")
        spec = replace(spec, centre_thickness_tolerance=Tolerance("0.00002", "0.00001"),
                       outline_tolerance=Tolerance("0", "0.00002"), surfaces=surfaces)
        sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["centre_thickness"].text, "5.000049 +0.00002/-0.00001")
        self.assertEqual(dims["outline_diameter"].text, "Ø25.40001 +0/-0.00002")
        self.assertEqual(dims["radius:S1"].text, "S1  R 50.00004 +0.001/-0.0005 CX")
        self.assertEqual(dims["radius:S2"].text, "S2  R 61.0000051 +0.2%/-0.1% CX")
        self.assertEqual(ld.nominal_problems(sheet, part, spec), [])
        callouts = {c["feature"]: c for c in sheet.callouts}
        self.assertEqual(callouts["centre_thickness"]["limits_mm"], {"lower": "5.000039", "upper": "5.000069"})
        self.assertEqual(callouts["radius:S2"]["limits_mm"], {"lower": "60.9390050949", "upper": "61.1220051102"})
        self.assertEqual(callouts["centre_thickness"]["value_mm"], 5.000049)

    def test_a_rounded_toleranced_nominal_is_never_drawn(self):
        """The guard: were a toleranced nominal rounded (the drawing rule before the #114 review), no sheet."""

        from unittest import mock

        part = lens("L9", LensSurface("S1", FRONT, 0.0, radius_text="50", clear_aperture=circle("22")),
                    LensSurface("S2", BACK, 5.000049, radius_text="-50", clear_aperture=circle("22")), "5.000049",
                    circle("25.4"))
        spec = replace(complete_spec(part), centre_thickness_tolerance=Tolerance("0.00001", "0.00001"))
        with mock.patch.object(ld, "exact_number", ld.drawing_number):
            with self.assertRaises(ld.DrawingNotExact) as raised:
                ld.build_drawing(part, spec, tables_for(part, spec), CONTEXT)
        self.assertEqual(raised.exception.code, "DIMENSION_NOT_EXACT")
        self.assertIn("centre_thickness prints the nominal 5 with ±0.00001; the model states 5.000049",
                      raised.exception.problems)

    def test_rectangular_cylindrical_part_has_two_sections(self):
        _, _, sheet = self.layout("cylindrical")
        self.assertEqual([v.plane for v in sheet.views], ["XZ", "YZ"])
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["outline_width_x"].text, "20 +0/-0.05")
        self.assertEqual(dims["outline_width_y"].text, "12 +0/-0.05")
        self.assertEqual(dims["clear_aperture:S1:X"].text, "CA 18")
        self.assertEqual(dims["clear_aperture:S1:Y"].text, "CA 10")
        self.assertEqual(dims["surface:S1:XZ"].text, "S1  CYL, see section YZ")
        self.assertEqual(dims["radius:S1"].text, "S1  R 25.84 ±0.1 CX CYL")
        self.assertIn("centre_thickness", dims)
        self.assertIn("edge_thickness:XZ", dims)
        self.assertIn("edge_thickness:YZ", dims)
        # the sections stand on one axis (side by side) or one vertex line (one above the other)
        xz, yz = sheet.views
        self.assertTrue(math.isclose(xz.transform.origin[1], yz.transform.origin[1])
                        or math.isclose(xz.transform.origin[0], yz.transform.origin[0]))

    def test_unstated_values_are_not_drawn(self):
        part = biconvex()
        _, _, sheet = self.layout("biconvex", "draft")
        dims = by_feature(all_annotations(sheet))
        self.assertEqual(dims["outline_diameter"].text, "Ø25.4")
        self.assertEqual(dims["centre_thickness"].text, "5")
        self.assertEqual(dims["radius:S1"].text, "S1  R 50 CX")
        self.assertFalse(any(f.startswith("chamfer:") for f in dims))
        spec = complete_spec(part, chamfer=False)
        sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
        self.assertFalse(any(a.feature.startswith("chamfer:") for a in all_annotations(sheet)))

    def test_text_the_pdf_cannot_print(self):
        part = biconvex()
        spec = complete_spec(part)
        context = ld.DrawingContext("投影.json", "ab" * 32, "0.6.0", "0.15.0")
        sheet = ld.layout(part, spec, tables_for(part, spec), context)
        self.assertIn("??.json (sha256 abababababab)", sheet_texts(sheet))

    def test_wrap_never_breaks_a_number(self):
        # a tolerance breaks after its "/", between its two limits
        self.assertEqual(ld.wrap("+0.00000125/-0.000000625", 20.0), ["+0.00000125/", "-0.000000625"])
        self.assertEqual(ld.wrap("R 80.123456789 ±0.1 CX", 15.0), ["R", "80.123456789", "±0.1 CX"])
        # a number wider than the line stays whole (and overflows it); a word without numbers still breaks
        self.assertEqual(ld.wrap("x 1.23456789012345678", 8.0), ["x", "1.23456789012345678"])
        self.assertEqual(ld.wrap("+0.00000125/-0.000000625", 8.0), ["+0.00000125/", "-0.000000625"])
        self.assertTrue(all(len(line) < 10 for line in ld.wrap("a" * 40, 10.0)))
        for text in ("1.5e-07", "±0.2%", "-12.75", "1,090", "400-700", "1,050-1,550", "3×0.16"):
            self.assertEqual(ld.wrap(f"ab {text}", 6.0), ["ab", text])
        # a band in a coating text keeps both ends whole (no "1,030-1," / "090nm", no "-1,550" read as negative)
        self.assertEqual(ld.wrap("Ravg<0.25%@1,030-1,090nm", 30.0), ["Ravg<0.25%@", "1,030-1,090nm"])
        # identifiers (the title block's part number) break anywhere, as before
        self.assertEqual("".join(ld.wrap("4" * 40, 30.0, whole_numbers=False)), "4" * 40)
        self.assertGreater(len(ld.wrap("4" * 40, 30.0, whole_numbers=False)), 1)

    def test_a_number_wider_than_its_cell_is_reported(self):
        part, spec, tables = drawn("biconvex")
        tables["iso_table"]["rows"][0][1] = "R 50." + "0" * 100 + "1 CX"
        sheet = ld.layout(part, spec, tables, CONTEXT)
        problems = ld.layout_problems(sheet)
        self.assertTrue(any("'50." + "0" * 100 + "1' is" in p and "wider than its" in p
                            for p in problems), problems)
        with self.assertRaises(ld.DrawingDoesNotFit) as caught:
            ld.build_drawing(part, spec, tables, CONTEXT)
        self.assertEqual(caught.exception.code, "DRAWING_DOES_NOT_FIT")

    def test_a_long_numeric_part_number_breaks_in_the_title_block(self):
        part, spec, tables = drawn("biconvex")
        spec = replace(spec, part_number="4006381333931202612060000012345678901234")
        sheet = ld.layout(part, spec, tables, CONTEXT)
        self.assertEqual(ld.layout_problems(sheet), [])
        self.assertEqual("".join(t for t in sheet_texts(sheet) if t.startswith("4006") or t.isdigit()),
                         "4006381333931202612060000012345678901234")

    def test_a_part_too_large_says_what_does_not_fit(self):
        part = lens("L9", LensSurface("S1", FRONT, 0.0, radius_text="40000"), LensSurface("S2", BACK, 500.0), "500",
                    circle("20000"))
        spec = complete_spec(part)
        with self.assertRaises(ld.DrawingDoesNotFit) as caught:
            ld.build_drawing(part, spec, tables_for(part, spec), CONTEXT)
        problems = caught.exception.problems
        self.assertTrue(any(p.startswith("the views (row) need ") and "at 1:50" in p for p in problems), problems)
        self.assertTrue(any(p.startswith("a free sheet area is ") for p in problems), problems)
        self.assertTrue(any("S1  R 40000 ±0.1 CX" in p for p in problems), problems)
        self.assertIn(problems[0], str(caught.exception))

    def test_size_range(self):
        for diameter, radius, ct in (("2", "1.5", "1.2"), ("150", "400", "20")):
            part = lens("L9", LensSurface("S1", FRONT, 0.0, radius_text=radius),
                        LensSurface("S2", BACK, float(ct)), ct, circle(diameter))
            spec = complete_spec(part)
            sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
            with self.subTest(diameter=diameter):
                self.assertEqual(ld.layout_problems(sheet), [])
                self.assertEqual(sheet.scale_text, "50:1" if diameter == "2" else "1:1")

    def test_radii_with_every_digit_of_an_import_fit(self):
        """Small lenses of prescriptions 5000548a and US04384765-1: a radius read from a curvature has some 24 digits.
        The table's surface columns take the room it needs, at a scale that shows the part."""

        for name, front, back, ct, ca_front, ca_back, diameter in (
                ("L2", "7.59600000000000041778", "-8.7219999999999992089146", "2.902", "7.78435929411",
                 "8.043617104422", "8.043617104422"),
                ("L1", "-13.612000000000000900896608", "36.445999999999999860120252", "4", "6", "6", "6"),
                ("L2:G2", "5.2000000000000004784", "-116.29000000000001418575194", "3.5", "8.6", "8.6", "8.6")):
            part = lens(name, LensSurface("S1", FRONT, 0.0, radius_text=front, clear_aperture=circle(ca_front)),
                        LensSurface("S2", BACK, float(ct), radius_text=back, clear_aperture=circle(ca_back)), ct,
                        circle(diameter))
            for spec in (complete_spec(part), draft_spec(part)):
                sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
                with self.subTest(part=name, complete=spec.complete):
                    self.assertEqual(ld.layout_problems(sheet), [])
                    self.assertGreaterEqual(sheet.scale, 10.0)

    def test_a_scale_whose_table_overflows_gives_way_to_a_smaller_one(self):
        """The scale is chosen for the whole sheet: 20:1 needs the narrow table beside the views, 10:1 does not."""

        part = lens("L2", LensSurface("S1", FRONT, 0.0, radius_text="7.596"),
                    LensSurface("S2", BACK, 2.902, radius_text="-8.722"), "2.902", circle("8.04"))
        spec = draft_spec(part)
        tables = tables_for(part, spec)
        self.assertEqual(ld.layout(part, spec, tables, CONTEXT).scale_text, "20:1")
        for cell in (1, 2, 3):
            tables["iso_table"]["rows"][0][cell] = "1." + "2" * 22
        sheet = ld.layout(part, spec, tables, CONTEXT)
        self.assertEqual(ld.layout_problems(sheet), [])
        self.assertEqual(sheet.scale_text, "10:1")

    def test_long_texts_of_tiny_lenses_keep_clear(self):
        """Texts far longer than the part: a clear aperture inside a larger outline (its text would cross the
        outline's extension line) and a radius whose leader above would cross another text."""

        def surface(sid, role, z, radius, ca):
            return LensSurface(sid, role, z, radius_text=radius, clear_aperture=circle(ca))

        parts = [lens("L5", surface("S1", FRONT, 0.0, "0.5909999999999999", "1.1752620182986"),
                      surface("S2", BACK, 0.59, "0.704", "0.6909867642786"), "0.59", circle("1.1752620182986")),
                 lens("L6", surface("S1", FRONT, 0.0, None, "0.4684111925052"),
                      surface("S2", BACK, 0.06, None, "0.3640527384996"), "0.06", circle("0.4684111925052")),
                 tiny()]
        for part in parts:
            for spec in (complete_spec(part), complete_spec(part, chamfer=False), draft_spec(part)):
                with self.subTest(part=part.element_id, complete=spec.complete,
                                  chamfers=any(x.chamfer for x in spec.surfaces.values())):
                    sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
                    self.assertEqual(ld.layout_problems(sheet), [])
                    self.assertEqual(sheet.scale_text, "50:1")
                    features = [a.feature for a in all_annotations(sheet)]
                    self.assertEqual(len(features), len(set(features)))
                    self.assertLessEqual({"clear_aperture:S1", "clear_aperture:S2", "radius:S1", "radius:S2",
                                          "outline_diameter", "centre_thickness", "edge_thickness"}, set(features))

    def test_radius_leaders_reach_concave_surfaces_through_the_air(self):
        """The leader from above ran through the glass of a concave surface's rim (US04384765-1 L1 and L6)."""

        l1 = lens("L1", LensSurface("S1", FRONT, 0.0, radius_text="-13.612", clear_aperture=circle("6")),
                  LensSurface("S2", BACK, 4.0, radius_text="36.446", clear_aperture=circle("6")), "4", circle("6"))
        l6 = lens("L6", LensSurface("S1", FRONT, 0.0, radius_text="1.517", clear_aperture=circle("3")),
                  LensSurface("S2", BACK, 1.73, radius_text="1.143", clear_aperture=circle("1.4"),
                              edge=circle("1.4")), "1.73", circle("3"))
        corner = lens("L2", LensSurface("S1", FRONT, 0.0, radius_text="50", clear_aperture=circle("39.88")),
                      LensSurface("S2", BACK, 2.2, radius_text="17.201", clear_aperture=circle("30.18"),
                                  edge=circle("30.18")), "2.2", circle("39.88"))
        for part in (l1, l6, corner, tiny(), meniscus_annulus()):
            half = part.outline.half_widths[0]
            for spec in (complete_spec(part), draft_spec(part)):
                sheet = ld.layout(part, spec, tables_for(part, spec), CONTEXT)
                self.assertEqual(ld.layout_problems(sheet), [])
                callouts = by_feature(all_annotations(sheet))
                for surface, side in ((part.front, -1), (part.back, 1)):
                    (u0, v0), (u1, v1) = callouts[f"radius:{surface.surface_id}"].points[:2]
                    profile = ld._Profile(surface, "XZ", half)
                    with self.subTest(part=part.element_id, complete=spec.complete, surface=surface.surface_id):
                        for i in range(1, 50):
                            u, v = u0 + (u1 - u0) * i / 50, v0 + (v1 - v0) * i / 50
                            if abs(v) <= half:
                                self.assertGreater(side * (u - profile.u(v)), 0.0)


def pdf_text(data: bytes) -> str:
    with TempDir() as tmp:
        path = tmp / "d.pdf"
        path.write_bytes(data)
        return subprocess.run(["pdftotext", str(path), "-"], check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout


def read_dxf(data: bytes):
    import ezdxf

    return ezdxf.read(io.StringIO(data.decode("utf-8")))


@requires_engine
@requires_ezdxf
class DrawingFileTests(unittest.TestCase):
    """``build_drawing``: the PDF and the DXF."""

    def test_files_are_deterministic(self):
        import ezdxf

        flag = ezdxf.options.write_fixed_meta_data_for_testing
        part, spec, tables = drawn("asphere", "draft")
        first = ld.build_drawing(part, spec, tables, CONTEXT)
        second = ld.build_drawing(part, spec, tables, CONTEXT)
        self.assertEqual(first.pdf, second.pdf)
        self.assertEqual(first.dxf, second.dxf)
        self.assertEqual(ezdxf.options.write_fixed_meta_data_for_testing, flag)
        # and in another process
        script = ("import sys, hashlib; sys.path[:0] = [sys.argv[1]]; "
                  "from tests.test_cad_export_drawing import drawn, CONTEXT; "
                  "from os_optics_kit.cad import lens_drawing as ld; "
                  "d = ld.build_drawing(*drawn('asphere', 'draft'), CONTEXT); "
                  "print(hashlib.sha256(d.pdf).hexdigest(), hashlib.sha256(d.dxf).hexdigest())")
        import hashlib

        expected = [hashlib.sha256(first.pdf).hexdigest(), hashlib.sha256(first.dxf).hexdigest()]
        for seed in ("1", "7"):  # ezdxf orders some records by set iteration (string hashes)
            env = {**os.environ, "PYTHONHASHSEED": seed}
            out = subprocess.run([sys.executable, "-c", script, str(ROOT)], check=True, capture_output=True,
                                 text=True, cwd=ROOT, env=env).stdout.split()
            self.assertEqual(out, expected, seed)
        for data in (first.pdf, first.dxf):
            self.assertNotIn(str(Path.home()).encode(), data)

    def test_drawing_record(self):
        part, spec, tables = drawn("biconvex")
        drawing = ld.build_drawing(part, spec, tables, CONTEXT)
        self.assertEqual((drawing.sheet, drawing.scale), ("A3", "5:1"))
        self.assertEqual(drawing.callouts, ld.layout(part, spec, tables, CONTEXT).callouts)
        json.dumps(drawing.callouts)

    def test_dxf_units_layers_and_audit(self):
        for name in PARTS:
            for kind in ("complete", "draft"):
                part, spec, tables = drawn(name, kind)
                doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
                with self.subTest(part=name, spec=kind):
                    self.assertEqual(doc.dxfversion, "AC1027")
                    self.assertEqual(doc.header["$INSUNITS"], 4)
                    self.assertEqual(doc.header["$MEASUREMENT"], 1)
                    self.assertFalse(doc.audit().has_errors)
                    layers = {e.dxf.layer for e in doc.modelspace()}
                    expected = {"OUTLINE", "HATCH", "CENTER", "DIMENSION", "TABLE", "TEXT", "FRAME"}
                    self.assertEqual(layers, expected | ({"DRAFT"} if kind == "draft" else set()))
                    self.assertTrue(all(name in doc.layers for name in ld.LAYER_STYLES))

    def test_dxf_dimensions_measure_the_true_geometry(self):
        for name in PARTS:
            part, spec, tables = drawn(name)
            sheet = ld.layout(part, spec, tables, CONTEXT)
            doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
            linear = [a for a in all_annotations(sheet) if a.kind == "LINEAR"]
            dimensions = list(doc.modelspace().query("DIMENSION"))
            self.assertEqual(len(dimensions), len(linear))
            for a, dim in zip(linear, dimensions):
                with self.subTest(part=name, feature=a.feature):
                    self.assertAlmostEqual(dim.get_measurement(), a.value_mm, places=6)
                    self.assertEqual(dim.dxf.layer, "DIMENSION")
                    override = dim.override()
                    self.assertEqual(override.get("dimdec"), min(a.decimals, 8))
                    self.assertEqual(override.get("dimtol"), 0)  # the text states the tolerance itself
                    # the text is written out: the PDF label's text, on one line (the size the layout checked)
                    t = a.tolerance
                    if t is not None and t.unit == "mm":
                        self.assertAlmostEqual(override.get("dimtp"), t.plus)
                        self.assertAlmostEqual(override.get("dimtm"), t.minus)
                    self.assertNotIn("<>", dim.dxf.text)
                    self.assertEqual(dim.dxf.text, drawing_pdf.printable(a.text))
                    self.assertEqual(a.text.startswith("("), a.reference)
            leaders = list(doc.modelspace().query("LEADER"))
            self.assertEqual(len(leaders), len(all_annotations(sheet)) - len(linear))

    def test_dxf_texts_sit_where_the_layout_checked_them(self):
        """A DIMENSION's text is at its PDF label's place (DIMTMOVE 2: a user location, no leader), and a text moved
        beyond the dimension line's end has the line extended under it, as on the PDF."""

        for name in PARTS:
            part, spec, tables = drawn(name)
            sheet = ld.layout(part, spec, tables, CONTEXT)
            doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
            linear = [a for a in all_annotations(sheet) if a.kind == "LINEAR"]
            extensions = [(tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2])
                          for e in doc.modelspace().query("LINE[layer=='DIMENSION']")]
            for a, dim in zip(linear, doc.modelspace().query("DIMENSION")):
                with self.subTest(part=name, feature=a.feature):
                    self.assertEqual(dim.override().get("dimtmove"), 2)
                    (mtext,) = doc.blocks.get(dim.dxf.geometry).query("MTEXT")
                    self.assertEqual(mtext.dxf.attachment_point, 5)
                    self.assertAlmostEqual(mtext.dxf.get("rotation", 0.0), a.label.rotation)
                    angle = math.radians(a.label.rotation)
                    middle = (a.label.position[0] - 0.5 * a.label.height * math.sin(angle),
                              a.label.position[1] + 0.5 * a.label.height * math.cos(angle))
                    self.assertAlmostEqual(mtext.dxf.insert.x * sheet.scale, middle[0], places=6)
                    self.assertAlmostEqual(mtext.dxf.insert.y * sheet.scale, middle[1], places=6)
                    if a.text_line is not None:
                        start, end = (tuple(c / sheet.scale for c in p) for p in a.text_line.points)
                        self.assertTrue(any(math.dist(s, start) < 1e-6 and math.dist(e, end) < 1e-6
                                            for s, e in extensions), (start, end, extensions))
            self.assertEqual(len(extensions), sum(a.text_line is not None for a in linear))
        # the cemented part's centre thickness text is wider than the room between its arrows
        sheet = ld.layout(*drawn("cemented"), CONTEXT)
        self.assertIsNotNone(by_feature(all_annotations(sheet))["centre_thickness"].text_line)

    def test_dxf_dimension_texts_render_clear_of_their_lines(self):
        """Drawn by ezdxf's own renderer (the drawing add-on), every DIMENSION text is clear of the dimension's lines
        and of the line extended under a moved text, symmetric and asymmetric tolerances alike (an MTEXT tolerance
        stack, two rows centred on the label's place, ran through its own dimension line)."""

        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.recorder import Recorder

        cases = [(name, *drawn(name)) for name in PARTS]
        part, spec, tables = drawn("biconvex")
        asymmetric = replace(spec, centre_thickness_tolerance=Tolerance("0.1", "0"))
        cases.append(("biconvex +0.1/-0", part, asymmetric, tables_for(part, asymmetric)))
        for name, part, spec, tables in cases:
            sheet = ld.layout(part, spec, tables, CONTEXT)
            doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
            msp = doc.modelspace()
            moved = [(e.dxf.start, e.dxf.end) for e in msp.query("LINE[layer=='DIMENSION']")]
            for dim in msp.query("DIMENSION"):
                block = doc.blocks.get(dim.dxf.geometry)
                (mtext,) = block.query("MTEXT")
                recorder = Recorder()
                Frontend(RenderContext(doc), recorder).draw_entities([mtext])
                box = recorder.player().bbox()
                paper = (box.extmin.x * sheet.scale + 0.05, box.extmin.y * sheet.scale + 0.05,
                         box.extmax.x * sheet.scale - 0.05, box.extmax.y * sheet.scale - 0.05)
                lines = [(e.dxf.start, e.dxf.end) for e in block.query("LINE")] + moved
                with self.subTest(part=name, text=mtext.text):
                    crossing = [(tuple(p)[:2], tuple(q)[:2]) for p, q in lines
                                if ld.segment_hits_box((p.x * sheet.scale, p.y * sheet.scale),
                                                       (q.x * sheet.scale, q.y * sheet.scale), paper)]
                    self.assertEqual(crossing, [])

    def test_dxf_text_survives_regeneration(self):
        """A CAD program that regenerates a DIMENSION from the entity (ezdxf here, which ignores the entity's DIMDEC
        override) prints the same text as the exported block: the nominal is never formatted again."""

        part = lens("L9", LensSurface("S1", FRONT, 0.0, radius_text="50", clear_aperture=circle("22.00001")),
                    LensSurface("S2", BACK, 5.000049, radius_text="-50", clear_aperture=circle("22.00001")),
                    "5.000049", circle("25.40001"))
        spec = replace(complete_spec(part), centre_thickness_tolerance=Tolerance("0.00001", "0.00001"),
                       outline_tolerance=Tolerance("0", "0.00002"))
        doc = read_dxf(ld.build_drawing(part, spec, tables_for(part, spec), CONTEXT).dxf)

        def shown(dim) -> str:
            return "".join(m.plain_text() for m in doc.blocks.get(dim.dxf.geometry).query("MTEXT"))

        dims = list(doc.modelspace().query("DIMENSION"))
        exported = [shown(d) for d in dims]
        for dim in dims:
            dim.render()
        self.assertEqual([shown(d) for d in dims], exported)
        self.assertIn("5.000049 ±0.00001", exported)
        self.assertIn("Ø25.40001 +0/-0.00002", exported)
        self.assertIn("Øe 22.00001", exported)

    def test_dxf_part_is_true_size(self):
        part, spec, tables = drawn("meniscus")
        doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
        arcs = sorted(e.dxf.radius for e in doc.modelspace().query("ARC[layer=='OUTLINE']"))
        self.assertEqual(arcs, [20.0, 30.0])
        rims = [e for e in doc.modelspace().query("LWPOLYLINE[layer=='OUTLINE']")
                if len(e) == 2 and abs(e[0][1] - e[1][1]) < 1e-12]
        self.assertEqual(len(rims), 2)
        span = abs(rims[0][0][1] - rims[1][0][1])
        self.assertAlmostEqual(span, 25.0, places=9)
        # the sheet around it is scaled by 1/scale: the frame is 390 x 277 paper mm
        frame = max(doc.modelspace().query("LWPOLYLINE[layer=='FRAME']"), key=lambda e: len(e))
        xs = [p[0] for p in frame]
        self.assertAlmostEqual(max(xs) - min(xs), 390.0 / 5.0, places=9)

    def test_dxf_texts(self):
        part, spec, tables = drawn("asphere", "draft")
        doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
        texts = {e.dxf.text for e in doc.modelspace().query("TEXT")}
        for expected in ("L3", ld.DRAFT_STATUS, "MISSING PRODUCTION DATA", "S1  R 15.5 CX ASPH", "ISO 10110"):
            self.assertIn(expected, texts)
        heights = {round(e.dxf.height * 10, 9) for e in doc.modelspace().query("TEXT[layer!='DRAFT']")}
        self.assertTrue(heights and min(heights) >= ld.TEXT_HEIGHT - 1e-9, heights)

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext (poppler-utils) is not installed")
    def test_pdf_text_is_extractable(self):
        part, spec, tables = drawn("asphere")
        text = pdf_text(ld.build_drawing(part, spec, tables, CONTEXT).pdf)
        for expected in ("Ø20 +0/-0.05", "6 ±0.1", "S1 R 15.5 ±0.1 CX ASPH", "λ/4 MgF2", "PL (R ∞)",
                         "5/ 3×0.16; L2×0.004", "4/ 3'", "OSK-L3", "PRODUCTION", "ISO 10110 SPECIFICATION"):
            self.assertIn(expected, re.sub(r"[ \t]+", " ", text), expected)


@requires_engine
@requires_ezdxf
class EngineFixtureDrawingTests(unittest.TestCase):
    """Every exportable element of the shared fixture Projects, through ``lens_source`` and ``lens_spec``."""

    def test_fixture_parts_draw_cleanly(self):
        try:
            from os_optics_kit.cad import lens_source, lens_spec
            from tests import lens_export_fixtures as fx
        except ImportError as exc:  # pragma: no cover - the other lanes' modules
            self.skipTest(f"lens export modules missing: {exc}")
        drawn_ids = []
        for build in (fx.several_lenses_project, fx.compound_project):
            document = build()
            with TempDir() as tmp:
                path = tmp / "project.json"
                path.write_text(json.dumps(document), encoding="utf-8")
                ids = [c["instance_id"] for c in document["components"] if c.get("optical_role") != "source"]
                selection = lens_source.read_selection(path, ids)
            for part in selection.parts:
                spec = lens_spec.resolve(part, None)
                tables = lens_spec.drawing_tables(part, spec)
                sheet = ld.layout(part, spec, tables, CONTEXT)
                with self.subTest(element=part.element_id):
                    self.assertEqual(ld.layout_problems(sheet), [])
                    self.assertTrue(sheet.draft)
                    doc = read_dxf(ld.build_drawing(part, spec, tables, CONTEXT).dxf)
                    self.assertFalse(doc.audit().has_errors)
                    linear = [a for a in all_annotations(sheet) if a.kind == "LINEAR"]
                    for a, dim in zip(linear, doc.modelspace().query("DIMENSION")):
                        self.assertAlmostEqual(dim.get_measurement(), a.value_mm, places=6)
                drawn_ids.append(part.element_id)
        self.assertGreaterEqual(len(drawn_ids), 6)


if __name__ == "__main__":
    unittest.main()
