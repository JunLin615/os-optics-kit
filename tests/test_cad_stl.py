"""The STL reader on files written here: ASCII (CRLF, tabs, upper case, exponents, several solids) and binary (a header
beginning with "solid", float32 corners), units, winding kept as written, and refusals."""

from __future__ import annotations

import math
from pathlib import Path
import struct
import unittest

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import meshes, stl
from tests.test_cad_meshes import cube, reversed_mesh, tube, tube_volume
from tests.workflow_fixtures import TempDir


def facets(mesh, normals=True):
    """Each triangle's stored normal (its winding's unit normal, or zero) and corners."""
    out = []
    for t in mesh.triangles:
        a, b, c = (mesh.vertices[i] for i in t)
        n = meshes._area_vector(mesh.vertices, t)
        size = math.sqrt(sum(x * x for x in n))
        out.append((tuple(x / size for x in n) if normals else (0.0, 0.0, 0.0), a, b, c))
    return out


def ascii_text(solids, newline="\n", style=None):
    """ASCII STL of ``(name, facets)`` blocks; ``style`` formats each number."""
    style = style or repr
    lines = []
    for name, rows in solids:
        lines.append(f"solid {name}".rstrip())
        for n, a, b, c in rows:
            lines.append("  facet normal " + " ".join(style(x) for x in n))
            lines.append("    outer loop")
            lines += ["      vertex " + " ".join(style(x) for x in p) for p in (a, b, c)]
            lines += ["    endloop", "  endfacet"]
        lines.append(f"endsolid {name}".rstrip())
    return newline.join(lines) + newline


def binary_bytes(rows, header=b"binary STL"):
    data = header.ljust(80, b" ") + struct.pack("<I", len(rows))
    for n, a, b, c in rows:
        data += struct.pack("<12fH", *n, *a, *b, *c, 0)
    return data


class StlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TempDir()
        self.dir = self.tmp.__enter__()

    def tearDown(self):
        self.tmp.__exit__(None, None, None)

    def write(self, name, content):
        path = Path(self.dir, name)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return path

    def assert_refused(self, code, path, **kwargs):
        with self.assertRaises(wc.WorkflowError) as caught:
            stl.read_stl(path, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_ascii_cube(self):
        doc = stl.read_stl(self.write("cube.stl", ascii_text([("block", facets(cube(10.0, (1.0, 2.0, 3.0))))])))
        self.assertEqual((doc.format, doc.file_unit, doc.scale_to_mm, doc.unit_assumed), ("STL", None, 1.0, True))
        (body,) = doc.bodies
        self.assertEqual((body.body_id, body.name, body.kind, body.faces), ("B1", "block", "MESH", ()))
        self.assertEqual((len(body.handle.vertices), len(body.handle.triangles)), (8, 12))
        self.assertIsNone(meshes.problems(body.handle))
        self.assertAlmostEqual(body.volume_mm3, 1000.0, places=9)
        self.assertAlmostEqual(body.area_mm2, 600.0, places=9)
        self.assertEqual(body.box, ((-4.0, -3.0, -2.0), (6.0, 7.0, 8.0)))
        for got, want in zip(body.centroid, (1.0, 2.0, 3.0)):
            self.assertAlmostEqual(got, want, places=12)

    def test_ascii_crlf_tabs_upper_case_and_exponents(self):
        mesh = tube(12, 1.25, 4.5, 3.0)
        plain = stl.read_stl(self.write("plain.stl", ascii_text([("t", facets(mesh))])))
        text = ascii_text([("t", facets(mesh))], newline="\r\n", style=lambda x: f"{x:.17E}").replace("  ", "\t")
        text = text.replace("facet normal", "FACET NORMAL").replace("vertex", "VERTEX").replace("endsolid", "ENDSOLID")
        odd = stl.read_stl(self.write("odd.stl", text))
        self.assertEqual(odd.bodies[0].handle, plain.bodies[0].handle)
        self.assertEqual(len(odd.bodies[0].handle.vertices), 48)
        self.assertAlmostEqual(odd.bodies[0].volume_mm3, tube_volume(12, 1.25, 4.5, 3.0), places=9)

    def test_ascii_solids_are_bodies(self):
        text = ascii_text([("first part", facets(cube())), ("", facets(tube(start=20.0)))])
        doc = stl.read_stl(self.write("two.stl", text))
        self.assertEqual([(b.body_id, b.name) for b in doc.bodies], [("B1", "first part"), ("B2", None)])
        self.assertAlmostEqual(doc.bodies[1].volume_mm3, tube_volume(8, 3.0, 10.0, 5.0), places=9)

    def test_binary_starting_with_solid_and_float32_welding(self):
        mesh = tube(16, 2.1, 6.3, 4.7, turn=0.3)
        doc = stl.read_stl(self.write("bin.stl", binary_bytes(facets(mesh), header=b"solid exported by a CAD system")))
        self.assertEqual(doc.header["encoding"], "BINARY")
        (body,) = doc.bodies
        self.assertIsNone(body.name)
        self.assertEqual((len(body.handle.vertices), len(body.handle.triangles)), (64, 128))
        self.assertIsNone(meshes.problems(body.handle))
        self.assertAlmostEqual(body.volume_mm3, tube_volume(16, 2.1, 6.3, 4.7), delta=1e-5)

    def test_scale_and_stated_unit(self):
        path = self.write("inch.stl", binary_bytes(facets(cube(2.0))))
        doc = stl.read_stl(path, scale_to_mm=25.4, unit="in")
        self.assertEqual((doc.scale_to_mm, doc.unit_assumed), (25.4, False))
        self.assertAlmostEqual(doc.bodies[0].volume_mm3, 50.8 ** 3, delta=1e-6)
        self.assertEqual(doc.bodies[0].box[1], (25.4, 25.4, 25.4))

    def test_winding_is_kept_and_disagreeing_normals_are_noted(self):
        inverted = reversed_mesh(cube())
        doc = stl.read_stl(self.write("inv.stl", ascii_text([("x", facets(inverted))])))
        body = doc.bodies[0]
        self.assertAlmostEqual(body.volume_mm3, -1000.0, places=9)
        self.assertIsNotNone(meshes.problems(body.handle))
        oriented, _ = meshes.orient(body.handle)
        self.assertIsNone(meshes.problems(oriented))
        # the same winding with the outward normals of the cube: every stored normal disagrees (one more note)
        rows = [(n, a, b, c) for (n, *_), (_, a, b, c) in zip(facets(cube()), facets(inverted))]
        disagreeing = stl.read_stl(self.write("normals.stl", ascii_text([("x", rows)]))).bodies[0]
        self.assertEqual(disagreeing.handle, body.handle)
        self.assertEqual(len(disagreeing.notes), len(body.notes) + 1)
        unstated = stl.read_stl(self.write("zero.stl", ascii_text([("x", facets(inverted, normals=False))]))).bodies[0]
        self.assertEqual(len(unstated.notes), len(body.notes))

    def test_open_box_and_two_shells_are_read(self):
        box = cube()
        open_rows = facets(box)[2:]
        far = facets(cube(2.0, (30.0, 0.0, 0.0)))
        body = stl.read_stl(self.write("open.stl", binary_bytes(open_rows + far))).bodies[0]
        self.assertEqual(len(meshes.shells(body.handle)), 2)
        self.assertIsNotNone(meshes.problems(body.handle))
        self.assertIsNone(meshes.problems(body.handle, closed=False))

    def test_collapsed_triangles_are_dropped(self):
        rows = facets(cube())
        point = (1.0, 1.0, 1.0)
        rows.append(((0.0, 0.0, 1.0), point, point, (2.0, 2.0, 2.0)))
        body = stl.read_stl(self.write("c.stl", ascii_text([("x", rows)]))).bodies[0]
        self.assertEqual(len(body.handle.triangles), 12)
        self.assertIsNone(meshes.problems(body.handle))

    def test_trailing_bytes_after_a_binary_file_are_warned(self):
        doc = stl.read_stl(self.write("pad.stl", binary_bytes(facets(cube())) + b"\0" * 7))
        self.assertEqual([w["code"] for w in doc.warnings], ["STL_TRAILING_BYTES"])
        self.assertEqual(len(doc.bodies[0].handle.triangles), 12)

    def test_refusals(self):
        data = binary_bytes(facets(cube()))
        self.assert_refused("STL_UNREADABLE", self.write("cut.stl", data[:-10]))
        self.assert_refused("STL_UNREADABLE", self.write("short.stl", b"\x01\x02\x03"))
        self.assert_refused("STL_UNREADABLE", self.write("missing.stl", b"x").with_name("absent.stl"))
        text = ascii_text([("x", facets(cube()))]).splitlines()
        for line, wrong in ((11, "      vertex 1.0 two 3.0"), (10, "    outer"), (11, "      vertex 1 2 nan")):
            broken = list(text)
            broken[line - 1] = wrong
            error = self.assert_refused("STL_UNREADABLE", self.write("bad.stl", "\n".join(broken)))
            self.assertEqual(error.details["line"], line)
        unfinished = "\n".join(ascii_text([("x", facets(cube()))]).splitlines()[:-1])
        self.assert_refused("STL_UNREADABLE", self.write("unfinished.stl", unfinished))
        self.assert_refused("STL_EMPTY", self.write("empty.stl", ""))
        self.assert_refused("STL_EMPTY", self.write("nothing.stl", "solid x\nendsolid x\n"))
        self.assert_refused("STL_EMPTY", self.write("none.stl", binary_bytes([])))
        point = (1.0, 2.0, 3.0)
        self.assert_refused("STL_EMPTY", self.write("flat.stl", ascii_text([("x", [((0.0, 0.0, 0.0), point, point, point)])])))
        with self.assertRaises(ValueError):
            stl.read_stl(self.write("ok.stl", data), scale_to_mm=0.0)


if __name__ == "__main__":
    unittest.main()
