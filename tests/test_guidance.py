"""Agent guidance shipped as data: the skill pages route case images and system views to the browser-free engine
snapshot and name the presentation tools that need Chrome, the study reference names the evaluation adapter, the
case README templates come in both languages with one placeholder set, AGENT_GUIDE.md keeps its budget, the study
guides keep their wrap width, and Markdown links to a heading resolve."""

import math
from pathlib import Path
import re
import unittest

from os_optics_kit import _frontmatter as fm
from os_optics_kit.contrib import _common as C
from tests.workflow_fixtures import ROOT

ENGINE_SNAPSHOT = "os-optics view RUN --no-browser --snapshot"
ENTRY = Path("skills") / "optical-design"
AREAS = ("tools", "contrib", "workflows", "guides")


def read(rel: str | Path) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def page(name: str, subpage: str | None = None) -> Path:
    """The repository path of reference ``name`` (``<area>/<name>.md`` under the entry folder), or of its subpage."""
    found = [ENTRY / area / f"{name}.md" for area in AREAS if (ROOT / ENTRY / area / f"{name}.md").is_file()]
    if len(found) != 1:
        raise AssertionError(f"reference {name!r}: expected one page, found {[p.as_posix() for p in found]}")
    return found[0] if subpage is None else found[0].with_suffix("") / subpage


def section(text: str, heading: str) -> str:
    """The body of the ``## heading`` section of a Markdown page ('' when absent)."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return match.group(1) if match else ""


def placeholders(template: str) -> set[str]:
    """The ``{{key}}`` names a template fills, its HTML comments excluded (``contrib`` drops them)."""
    return {m.group(1) for m in C.PLACEHOLDER_RE.finditer(C.COMMENT_RE.sub("", template))}


class AgentGuideTests(unittest.TestCase):
    def setUp(self):
        self.text = read("AGENT_GUIDE.md")

    def test_within_budget(self):
        budget = fm.BUDGETS["AGENT_GUIDE.md"]
        self.assertLessEqual(math.ceil(len(self.text) / 4), budget)


class SkillSplitTests(unittest.TestCase):
    def test_render_and_contrib_case_state_the_split(self):
        for name in ("render", "contrib-case"):
            with self.subTest(skill=name):
                text = read(page(name))
                self.assertIn(ENGINE_SNAPSHOT, text)
                self.assertRegex(text, r"[Cc]ase images (and plain system views )?(need no browser|come from the engine)")
                self.assertIn("no `render` extra", text)
                self.assertIn("Chrome or Chromium", text)

    def test_present_and_plot_route_system_views_to_the_engine(self):
        for name in ("present", "plot"):
            with self.subTest(skill=name):
                self.assertIn("os-optics view RUN --no-browser --snapshot", read(page(name)))

    def test_run_case_uses_the_catalog_filter(self):
        text = read(page("run-case"))
        self.assertNotIn("catalog-free", text)
        for needle in ("--catalog RELEASE|none", "--class", "cases vocabulary"):
            self.assertIn(needle, text)


FENCED = re.compile(r"^```.*?^```", re.M | re.S)
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
ADAPTER_MODULE = "os_optics_kit.study.evaluation_adapter"
ADAPTER_GUIDE = "docs/en/evaluation-adapter.md"


def heading_anchors(text: str) -> set[str]:
    """GitHub's anchors of the Markdown headings of ``text``: lower case, punctuation dropped, spaces to hyphens."""
    return {re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
            for heading in re.findall(r"^#{1,6} (.+)$", FENCED.sub("", text), re.M)}


def page_links(text: str) -> list[str]:
    """The Markdown link targets of ``text`` outside fenced code."""
    return MD_LINK.findall(FENCED.sub("", text))


class StudyDiscoveryTests(unittest.TestCase):
    """The evaluation adapter and zoom studies are reachable from the study reference."""

    def test_study_skill_names_the_adapter_where_a_sequential_optimiser_looks(self):
        text = read(page("study"))
        not_to_use = section(text, "When not to use")
        self.assertIn("sequential optimiser", not_to_use)
        self.assertIn(ADAPTER_MODULE, not_to_use)
        self.assertIn(ADAPTER_GUIDE, not_to_use)
        python = next(line for line in section(text, "Inputs").split("\n- ") if line.startswith("Python:"))
        self.assertIn("evaluation_adapter", python)
        self.assertIn("`zoom --study`", section(text, "Inputs"))
        self.assertIn(ADAPTER_MODULE, read(page("study", "recipe.md")))


class DocumentLinkTests(unittest.TestCase):
    """Every Markdown link to a heading of another page (or of the same page) names a heading that exists."""

    def test_document_anchors_resolve(self):
        pages = sorted((ROOT / "docs").rglob("*.md")) + [ROOT / name for name in
                                                         ("README.md", "README.zh-CN.md", "AGENT_GUIDE.md")]
        for page in pages:
            for link in page_links(page.read_text(encoding="utf-8")):
                if "://" in link or "#" not in link:
                    continue
                path, fragment = link.split("#", 1)
                target = (page.parent / path) if path else page
                if target.suffix != ".md" or not target.is_file():
                    continue
                with self.subTest(page=page.relative_to(ROOT).as_posix(), link=link):
                    self.assertIn(fragment, heading_anchors(target.read_text(encoding="utf-8")))

    def test_heading_anchor_rule(self):
        self.assertEqual(heading_anchors("## 2. Sweep the lens spacing\n## 带补偿的公差研究\n```\n# not a heading\n```"),
                         {"2-sweep-the-lens-spacing", "带补偿的公差研究"})


#: guides whose prose is wrapped; a table row or a code block keeps its own width
WRAPPED_GUIDES = ("docs/en/studies.md", "docs/en/evaluation-adapter.md")
WRAP_WIDTH = 120


def overlong_prose_lines(text: str, width: int = WRAP_WIDTH) -> list[int]:
    """Line numbers of prose lines longer than ``width`` characters, outside code blocks and tables."""
    found, code = [], False
    for number, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith("```"):
            code = not code
            continue
        if not code and not line.lstrip().startswith("|") and len(line) > width:
            found.append(number)
    return found


class GuideWrapTests(unittest.TestCase):
    """Prose added to the study guides keeps their wrap width (#45)."""

    def test_study_guides_keep_their_wrap_width(self):
        for rel in WRAPPED_GUIDES:
            with self.subTest(page=rel):
                self.assertEqual(overlong_prose_lines(read(rel)), [])

    def test_tables_and_code_blocks_keep_their_own_width(self):
        long = "x" * (WRAP_WIDTH + 1)
        self.assertEqual(overlong_prose_lines(f"short\n| {long} |\n```\n{long}\n```\n{long}\n"), [6])


class CaseReadmeTemplateTests(unittest.TestCase):
    def test_both_templates_exist_with_the_same_placeholders(self):
        english = read("templates/README.case.md")
        chinese = read("templates/README.case.zh-CN.md")
        expected = {"title", "language_links", "summary", "images", "name", "results_rows", "engine", "catalog_text",
                    "status"}
        self.assertEqual(placeholders(english), expected)
        self.assertEqual(placeholders(chinese), expected)

    def test_chinese_template_fills_completely(self):
        values = {key: f"<{key}>" for key in placeholders(read("templates/README.case.md"))}
        text = C.fill_template(read("templates/README.case.zh-CN.md"), values)
        self.assertNotIn("{{", text)
        self.assertNotIn("<!--", text)
        self.assertNotIn("\n\n\n", text)
        # the language line under the title: the two READMEs link each other
        self.assertTrue(text.startswith("# <title>\n\n<language_links>\n\n<summary>\n\n<images>\n"))

    def test_template_comments_name_the_engine_snapshot(self):
        for rel in ("templates/README.case.md", "templates/README.case.zh-CN.md"):
            with self.subTest(template=rel):
                comment = "".join(re.findall(r"<!--(.*?)-->", read(rel), re.S))
                self.assertIn("--no-browser --snapshot", comment)
                self.assertIn("cases images NAME", comment)


if __name__ == "__main__":
    unittest.main()
