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

    def test_a_block_taller_than_a_page_goes_on_on_the_next(self):
        """A paragraph or a table row taller than a page is split across pages, never run off the bottom."""
        height = 200.0
        paragraph = " ".join(f"word{n}" for n in range(2000))
        row = "| L1 | " + " ".join(f"v{n}" for n in range(3000)) + " |"
        for markdown in (paragraph + "\n", f"| Element | Value |\n| --- | --- |\n{row}\n| L2 | end |\n"):
            with self.subTest(markdown=markdown[:20]):
                pages = ep.paginate(ep.layout(markdown, 60), height)
                self.assertGreater(len(pages), 3)
                for page in pages:
                    self.assertLessEqual(sum(ep._height(line) for line in page), height)
                self.assertEqual(characters(printed(pages)).count("v") + characters(printed(pages)).count("w"),
                                 characters(markdown).count("v") + characters(markdown).count("w"))
        pages = ep.paginate(ep.layout(f"| Element | Value |\n| --- | --- |\n{row}\n", 60), height)
        for page in pages[1:]:  # the row's later pages start with the header again
            self.assertEqual(page[0].style, "bold")
        # a table that starts low on a page moves to the next with its header once, not twice
        pages = ep.paginate(ep.layout("text\n" * 25 + f"\n| Element | Value |\n| --- | --- |\n{row}\n", 60), height)
        headers = [sum(1 for line in page if line.style == "bold") for page in pages]
        self.assertEqual(headers[0], 0)
        self.assertTrue(all(count == 1 for count in headers[1:]), headers)

    def test_a_table_wider_than_the_page_is_printed_in_parts(self):
        """Too many columns to fit at their narrowest: parts that each repeat the first column and name their columns,
        so every cell is printed and no line is wider than the page."""
        count, width = 40, 100
        rows = [[f"C{i}" for i in range(count)]] + [[f"r{r}" if i == 0 else f"{r}.{i:02d}xx" for i in range(count)]
                                                    for r in range(3)]
        markdown = "\n".join("| " + " | ".join(row) + " |" for row in [rows[0], ["---"] * count, *rows[1:]]) + "\n"
        pages = ep.paginate(ep.layout(markdown, width), 100_000)
        text = printed(pages)
        self.assertLessEqual(max(map(len, text.splitlines())), width)
        notes = [line for line in text.splitlines() if line.startswith("Table part")]
        self.assertGreater(len(notes), 1)
        self.assertTrue(notes[0].startswith(f"Table part 1 of {len(notes)}: columns 1-"), notes[0])
        self.assertIn(f"of {count}", notes[0])
        # every cell, the first column once per part (cells wrap inside their columns: compare their characters)
        body = "\n".join(line for line in text.splitlines() if not line.startswith("Table part"))
        cells = "".join(c for row in rows for c in row) + "".join(row[0] for row in rows) * (len(notes) - 1)
        self.assertEqual(characters(body), characters(cells))
        self.assertEqual(words(text).count("r0"), len(notes))
        self.assertEqual(ep._columns_text([0, 4, 5, 6, 9]), "1, 5-7, 10")


@requires_matplotlib
class PdfTests(unittest.TestCase):
    def test_the_same_document_gives_the_same_bytes(self):
        first, replaced = ep.pdf_bytes(MARKDOWN, "manufacturing.pdf")
        self.assertEqual(replaced, [])
        self.assertTrue(first.startswith(b"%PDF-"))
        self.assertEqual(ep.pdf_bytes(MARKDOWN, "manufacturing.pdf")[0], first)
        self.assertNotIn(b"/CreationDate", first)
        self.assertGreaterEqual(ep.page_count(first), 2)

    def test_the_font_is_matplotlib_s_own_file(self):
        """The font is loaded by its file in matplotlib's data, not by name, and is the one embedded in the PDF; text
        with dollar signs is printed as written (no mathtext)."""
        import matplotlib

        for bold in (False, True):
            path = ep.font_path(bold)
            self.assertTrue(path.startswith(matplotlib.get_data_path()) and path.endswith(ep.FONT_FILES[bold]), path)
        data, replaced = ep.pdf_bytes("# Cost\n\nPrice $5 and $6 each\n", "t")
        self.assertEqual(replaced, [])
        self.assertIn(b"DejaVuSansMono", data)
        self.assertIn(b"DejaVuSansMono-Bold", data)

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
