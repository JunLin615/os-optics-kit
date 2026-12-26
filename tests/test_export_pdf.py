"""``export manufacturing --pdf``: the Markdown table typeset as a PDF by ``os_optics_kit.export_pdf`` (matplotlib, the
``plot`` extra)."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import unittest

from os_optics_kit import export_pdf as ep
from tests.test_cli import run_blocked
from tests.test_export_manufacturing import GOLDEN, MANUFACTURING, PROJECT, _export, requires_extraction
from tests.workflow_fixtures import TempDir

requires_matplotlib = unittest.skipUnless(importlib.util.find_spec("matplotlib"), "matplotlib (the plot extra) is not installed")

MARKDOWN = (GOLDEN / "manufacturing.md").read_text(encoding="utf-8")


def printed(pages) -> str:
    return "\n".join(line.text for page in pages for line in page)


def words(text: str) -> list[str]:
    return re.sub(r"[|\-]+", " ", text).split()


def characters(text: str) -> list[str]:
    """The characters of a text but spaces, bars and dashes (table rules), sorted: wrapping moves no character."""
    return sorted(re.sub(r"[\s|\-]+", "", text))


class LayoutTests(unittest.TestCase):
    def test_a_table_row_keeps_escaped_bars_and_loses_code_marks(self):
        self.assertEqual(ep._cells(r"| `L1` | a \| b | c \\ d |"), ["L1", "a | b", "c \\ d"])

    def test_every_word_of_the_markdown_is_printed(self):
        pages = ep.paginate(ep.layout(MARKDOWN, 120), 100_000)  # one page: no header comes again
        plain = ep._plain(re.sub(r"(?m)^#+ |^\| *(:?-+:? *\|)+ *$", "", MARKDOWN.replace("\\|", "")))
        self.assertEqual(characters(printed(pages)), characters(plain))

    def test_a_table_fits_the_page_and_wraps_its_long_cells(self):
        for width in (80, 120, 182):
            with self.subTest(width=width):
                lines = printed(ep.paginate(ep.layout(MARKDOWN, width), 10_000)).splitlines()
                self.assertLessEqual(max(map(len, lines)), max(width, max(len(w) for w in words(MARKDOWN)) + 2))

    def test_a_long_table_repeats_its_header_on_each_page(self):
        rows = "\n".join(f"| L{n} | {'x' * 30} |" for n in range(200))
        pages = ep.paginate(ep.layout(f"# Title\n\n| Element | Value |\n| --- | --- |\n{rows}\n", 100), 300)
        self.assertGreater(len(pages), 3)
        for page in pages[1:]:
            self.assertEqual((page[0].text.split(" | ")[0].strip(), page[0].style), ("Element", "bold"))
        body = [line.text.split(" | ")[0].strip() for page in pages for line in page if line.text.startswith("L")]
        self.assertEqual(body, [f"L{n}" for n in range(200)])


@requires_matplotlib
class PdfTests(unittest.TestCase):
    def test_the_same_document_gives_the_same_bytes(self):
        first, replaced = ep.pdf_bytes(MARKDOWN, "manufacturing.pdf")
        self.assertEqual(replaced, [])
        self.assertTrue(first.startswith(b"%PDF-"))
        self.assertEqual(ep.pdf_bytes(MARKDOWN, "manufacturing.pdf")[0], first)
        self.assertNotIn(b"/CreationDate", first)
        self.assertGreaterEqual(ep.page_count(first), 2)

    def test_a_character_the_font_lacks_is_said(self):
        _, replaced = ep.pdf_bytes("# Lens\n\nGlass 镜片 N-BK7 Ø ± µ\n", "t")
        self.assertEqual(replaced, ["片", "镜"])
        entry = ep.replaced_entry(replaced, "manufacturing.pdf")
        self.assertEqual((entry["code"], entry["status"]), ("PDF_CHARACTER_REPLACED", "DEGRADED"))
        self.assertIn("U+955C", entry["detail"])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TempDir())

    def test_without_matplotlib_nothing_is_written(self):
        project = self.temp / "lens.json"
        project.write_text(json.dumps(PROJECT), encoding="utf-8")
        done = run_blocked(["matplotlib"], "export", "manufacturing", str(project), "--out", str(self.temp / "out"), "--pdf")
        self.assertEqual(done.returncode, 4, done.stderr)
        error = json.loads(done.stderr)["error"]
        self.assertEqual(error["code"], "PLOT_EXTRA_MISSING")
        self.assertIn("os-optics-kit[plot]", error["message"])
        self.assertFalse((self.temp / "out").exists())

    @requires_extraction
    @requires_matplotlib
    def test_the_table_is_written_as_a_pdf_with_its_losses(self):
        project = self.temp / "物镜.json"
        shutil.copyfile(MANUFACTURING / "5000548a.json", project)
        out = self.temp / "out"
        code, reply, err = _export(project, out, "--spec", MANUFACTURING / "spec.json", "--pdf", "--xlsx")
        self.assertEqual((code, err, reply["files"]["pdf"]), (0, "", "manufacturing.pdf"))
        data = (out / "manufacturing.pdf").read_bytes()
        log = json.loads((out / "loss-log.json").read_text(encoding="utf-8"))
        self.assertEqual(log["files"]["pdf"]["sha256"], ep.wc.sha256_bytes(data))
        entry, = (e for e in log["entries"] if e["code"] == "PDF_CHARACTER_REPLACED")  # the Project's name, in the footer
        self.assertIn("'物' (U+7269)", entry["detail"])
        self.assertIn("PDF_CHARACTER_REPLACED", reply["degraded"])
        self.assertIn(b"PDF_CHARACTER_REPLACED", (out / "manufacturing.xlsx").read_bytes())
        code, reply, err = _export(project, out, "--overwrite")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse((out / "manufacturing.pdf").exists())


if __name__ == "__main__":
    unittest.main()
