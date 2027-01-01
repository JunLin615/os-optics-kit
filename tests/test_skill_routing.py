"""Documentation checks of the optical-design entry skill's routing (no agent runs here).

These tests read Markdown only. They check that the entry's description carries the English and Chinese trigger
terms, that representative user requests share a keyword with the route-table row that names the expected page,
that every reference page and subpage is reachable from SKILL.md by links, that every reference is listed on
commands.md or the contributed-commands pages it links, and that the entry is the only SKILL.md.
They state what the documentation offers an agent; they do not measure how any model routes a request.
"""

from collections import deque
from pathlib import Path
import re
import unittest

from os_optics_kit import _frontmatter as fm
from tests.workflow_fixtures import ROOT

ENTRY = ROOT / "skills" / "optical-design"
AREAS = ("tools", "contrib", "workflows", "guides")
#: a backticked link the skills validator checks: a path under an area folder, or an entry-root page
LINK = re.compile(r"`([a-z0-9-]+(?:/[a-z0-9-]+)*\.md)`")

EN_TRIGGERS = ("lens design", "optical design", "optical layout", "optical path design", "ray tracing",
               "optical simulation", "from scratch", "beam expander", "gaussian beam", "mtf", "tolerance", "optimization",
               "catalog parts", "os mech", "optomechanical assembly", "receivers", "breadboards",
               "starting point", "prescription", "spatial light modulator", "slm", "lcos", "dmd")
ZH_TRIGGERS = ("镜头设计", "从零设计", "光学设计", "光路设计", "光路仿真", "光学仿真", "初始结构", "空间光调制器",
               "光机装配", "面包板", "观察屏", "挡光", "装配干涉")

#: Route rows keyed by a linked page. Match the visible task label only, so a path such as
#: tools/plot.md cannot stand in for a missing keyword. "trac" covers "trace" and "tracing".
ROW_KEYWORDS = {
    "tools/observe.md": ("finite emitters", "mirror arrays", "off-axis images", "镜阵列", "负折射", "空中成像", "残像", "杂散光"),
    "workflows/run-case.md": ("worked case", "beam expander", "案例", "光学设计", "光路设计", "扩束"),
    "workflows/design-from-scratch.md": ("lens design", "from scratch", "imaging brief", "no match", "镜头设计", "从零设计"),
    "workflows/lens-starting-point.md": ("optional lens", "on or requested", "starting point", "prescription", "初始结构"),
    "tools/import-prescription.md": (".zmx", ".seq", ".len", "camera json", "import", "导入"),
    "guides/optomechanical-assembly.md": ("optomechanical assembly", "receivers", "breadboards", "光机装配",
                                         "面包板", "观察屏"),
    "tools/cad.md": ("cad", "step", "stl", "mount", "镜架"),
    "tools/barrel.md": ("barrel", "镜筒"),
    "tools/mechanical.md": ("os mech", "clips", "fit", "挡光", "装配干涉"),
    "tools/edit.md": ("edit", "修改"),
    "tools/summary.md": ("trac", "spot", "光路仿真", "光线追迹", "光斑"),
    "tools/sweep.md": ("sweep", "tolerance", "sensitivity", "扫描", "公差"),
    "tools/optimize.md": ("optimiz", "zoom", "优化", "变焦"),
    "workflows/design-tree.md": ("history", "branch", "roll back", "设计树", "分支"),
    "tools/mtf.md": ("mtf", "distortion", "sfr", "像质", "畸变"),
    "tools/candidates.md": ("catalog", "选型", "目录"),
    "tools/plot.md": ("plot", "report", "slides", "作图", "报告", "演示"),
    "tools/measurements.md": ("measurement", "测量数据"),
    "tools/modulator.md": ("slm", "lcos", "dmd", "空间光调制器", "调制器"),
    "contrib/contrib-case.md": ("contribute", "贡献"),
    "workflows/design-team.md": ("long", "team", "review", "learn", "长任务", "团队"),
}

#: representative requests and the page the entry should route each to (half of them in Chinese)
REQUESTS = (
    ("check the off-axis images of two mirror arrays", "tools/observe.md"),
    ("比较空中成像的残像和杂散光", "tools/observe.md"),
    ("design a 532 nm beam expander", "workflows/run-case.md"),
    ("build a lens from scratch for this imaging brief", "workflows/design-from-scratch.md"),
    ("there was no match for my lens design", "workflows/design-from-scratch.md"),
    ("use Lens to find a published prescription", "workflows/lens-starting-point.md"),
    ("import my spherical camera JSON", "tools/import-prescription.md"),
    ("optimize a multi-element imaging lens", "tools/optimize.md"),
    ("trace rays through my optical layout", "tools/summary.md"),
    ("find a starting point for a 50 mm f/2 lens", "workflows/lens-starting-point.md"),
    ("import this .zmx prescription", "tools/import-prescription.md"),
    ("place both receivers on the shared board", "guides/optomechanical-assembly.md"),
    ("把观察屏装到面包板上", "guides/optomechanical-assembly.md"),
    ("use OS Mech to locate clips from a retainer", "tools/mechanical.md"),
    ("检查遮光环是否挡光和装配干涉", "tools/mechanical.md"),
    ("trace my lens STEP file in its mount", "tools/cad.md"),
    ("put a barrel around my lens and see the vignetting", "tools/barrel.md"),
    ("tolerance analysis of my doublet", "tools/tolerance.md"),
    ("MTF of my lens", "tools/mtf.md"),
    ("edit the thickness of L1 and rerun", "tools/edit.md"),
    ("pick catalog parts for a 780 nm focusing lens", "tools/candidates.md"),
    ("make slides and a report of the sweep", "tools/present.md"),
    ("simulate a DMD pattern", "tools/modulator.md"),
    ("roll back to the design before the last change", "workflows/design-tree.md"),
    ("vortex phase on an LCOS SLM", "tools/modulator.md"),
    ("帮我做镜头设计", "workflows/design-from-scratch.md"),
    ("不用检索，从零设计一个成像物镜", "workflows/design-from-scratch.md"),
    ("用 Lens 找已发表的初始结构", "workflows/lens-starting-point.md"),
    ("导入这份相机 JSON", "tools/import-prescription.md"),
    ("用扫描结果作图并做演示", "tools/present.md"),
    ("做一个光学设计", "workflows/run-case.md"),
    ("光路设计：把激光扩束到 10 mm", "workflows/run-case.md"),
    ("光路仿真 看一下光斑", "tools/summary.md"),
    ("找一个镜头初始结构", "workflows/lens-starting-point.md"),
    ("对这个双胶合透镜做公差分析", "tools/tolerance.md"),
    ("优化这个成像镜头", "tools/optimize.md"),
    ("看看镜头的像质和畸变", "tools/field.md"),
    ("从目录里选型一个平凸透镜", "tools/candidates.md"),
    ("分析探测器的测量数据", "tools/measurements.md"),
    ("把我的设计贡献成一个案例", "contrib/contrib-case.md"),
    ("在空间光调制器上生成涡旋相位", "tools/modulator.md"),
    ("查看设计树里的分支", "workflows/design-tree.md"),
    ("把这个镜架的 CAD 模型放进光路", "tools/cad.md"),
    ("给这个镜头加一个镜筒", "tools/barrel.md"),
    ("run a long design with a team and independent reviews", "workflows/design-team.md"),
    ("这是一个长任务，组织一个设计团队", "workflows/design-team.md"),
)


def entry_text() -> str:
    return (ENTRY / "SKILL.md").read_text(encoding="utf-8")


def route_rows() -> list[str]:
    """The rows of the entry's "Route by task" table (header and rule excluded)."""
    match = re.search(r"^## Route by task\n(.*?)(?=^## |\Z)", entry_text(), re.M | re.S)
    assert match, "SKILL.md has no '## Route by task' section"
    rows = [line for line in match.group(1).splitlines() if line.startswith("| ")]
    return [row for row in rows[1:] if not re.fullmatch(r"[|\- ]+", row)]


def row_linking(path: str) -> str:
    rows = [row for row in route_rows() if f"`{path}`" in row]
    assert len(rows) == 1, f"{path}: linked from {len(rows)} route rows, expected one"
    return rows[0]


def links(page: Path) -> list[str]:
    """The checked links of a page: tokens under an area folder or without a folder, relative to the entry."""
    return [link for link in LINK.findall(page.read_text(encoding="utf-8"))
            if "/" not in link or link.split("/", 1)[0] in AREAS]


class EntryTriggerTests(unittest.TestCase):
    def test_description_carries_english_and_chinese_triggers(self):
        fields, _ = fm.split(entry_text())
        self.assertEqual(fields["name"], "optical-design")
        description = fields["description"]
        self.assertLessEqual(len(description), 1024)
        for term in EN_TRIGGERS + ZH_TRIGGERS:
            with self.subTest(term=term):
                self.assertIn(term, description.lower())


class RouteTableTests(unittest.TestCase):
    """For each request: the expected page is linked from the route table, and its row shares a keyword with the
    request. This checks the documentation an agent reads, not the agent's choice."""

    def test_keywords_are_in_their_rows(self):
        for first, keywords in ROW_KEYWORDS.items():
            task = row_linking(first).split("|")[1].lower()
            for keyword in keywords:
                with self.subTest(row=first, keyword=keyword):
                    self.assertIn(keyword, task)

    def test_requests_route_to_their_pages(self):
        self.assertGreaterEqual(len(REQUESTS), 16)
        chinese = [request for request, _ in REQUESTS if re.search(r"[一-鿿]", request)]
        self.assertGreaterEqual(2 * len(chinese), len(REQUESTS))
        rows = {first: row_linking(first) for first in ROW_KEYWORDS}
        for request, path in REQUESTS:
            with self.subTest(request=request):
                row = row_linking(path)
                first = next(name for name, text in rows.items() if text == row)
                shared = [keyword for keyword in ROW_KEYWORDS[first] if keyword in request.lower()]
                self.assertTrue(shared, f"{request!r} shares no keyword with the row of {path}")

    def test_every_row_has_keywords(self):
        named = {row_linking(first) for first in ROW_KEYWORDS}
        for row in route_rows():
            with self.subTest(row=row):
                self.assertIn(row, named)


class ReachabilityTests(unittest.TestCase):
    def test_every_route_path_exists(self):
        for row in route_rows():
            for path in LINK.findall(row):
                with self.subTest(path=path):
                    self.assertTrue((ENTRY / path).is_file(), f"{path} is not in the entry folder")

    def test_every_page_is_reachable_from_the_entry(self):
        seen, queue, broken = {"SKILL.md"}, deque(["SKILL.md"]), []
        while queue:
            current = queue.popleft()
            for link in links(ENTRY / current):
                if not (ENTRY / link).is_file():
                    broken.append(f"{current} -> {link}")
                elif link not in seen:
                    seen.add(link)
                    queue.append(link)
        self.assertEqual(broken, [])
        pages = {page.relative_to(ENTRY).as_posix() for page in ENTRY.rglob("*.md")}
        self.assertEqual(sorted(pages - seen), [], "pages not reachable from SKILL.md")
        self.assertIn("commands.md", seen)

    def test_commands_page_lists_every_reference(self):
        """Every reference is listed on commands.md or on the contributed-commands pages it links (contributed.md,
        then contributed-2.md, ... each linked from the previous page's last line)."""
        commands = (ENTRY / "commands.md").read_text(encoding="utf-8")
        chain = contributed_chain()
        listed = commands + "".join(text for _page, text in chain)
        references = sorted(page.relative_to(ENTRY).as_posix() for area in AREAS
                            for page in (ENTRY / area).glob("*.md"))
        self.assertTrue(references)
        for path in references:
            with self.subTest(path=path):
                self.assertIn(f"`{path}`", listed)
        # commands.md ends with the section that links the first contributed-commands page
        section = commands.rsplit("\n## ", 1)[-1]
        self.assertTrue(section.startswith("Contributed commands\n"), section)
        self.assertIn("`contributed.md`", section)
        self.assertIn("\n## Contributed commands\n", commands)

    def test_contributed_pages_form_a_chain(self):
        chain = contributed_chain()
        self.assertEqual(chain[0][0], "contributed.md")
        stray = sorted(page.name for page in ENTRY.glob("contributed*.md")
                       if page.name not in {name for name, _ in chain})
        self.assertEqual(stray, [], "contributed pages not linked from the previous page")
        for name, text in chain:
            with self.subTest(page=name):
                self.assertTrue(text.startswith("# optical-design: contributed commands\n"), name)
                self.assertLessEqual(fm.token_estimate(text), 900)


def contributed_chain() -> list[tuple[str, str]]:
    """``(name, text)`` of contributed.md and each next page its last line links (contributed-N.md)."""
    chain, name = [], "contributed.md"
    while name is not None and (ENTRY / name).is_file():
        text = (ENTRY / name).read_text(encoding="utf-8")
        chain.append((name, text))
        last = text.rstrip("\n").rsplit("\n", 1)[-1]
        found = re.findall(r"`(contributed-[0-9]+\.md)`", last)
        name = found[0] if found else None
    return chain


class ModulatorRouteTests(unittest.TestCase):
    """SLM work routes to the engine and the kit's modulator command; os-optics-lc is the optional source of an LCOS
    response from liquid-crystal cell physics, never a DMD route, linked by a URL that works from an installed
    skill (no checkout)."""

    PAGE = "tools/modulator/lcos-dmd.md"
    LC_GUIDE = "https://github.com/JunLin615/os-optics-lc#using-with-os-optics"

    def sections(self) -> dict[str, str]:
        text = (ENTRY / self.PAGE).read_text(encoding="utf-8")
        parts = re.split(r"^## (.+)$", text, flags=re.M)
        return {title: body for title, body in zip(parts[1::2], parts[2::2])}

    def test_route_row_and_reference_link_the_page(self):
        self.assertIn(f"`{self.PAGE}`", row_linking("tools/modulator.md"))
        self.assertIn(f"`{self.PAGE}`", (ENTRY / "tools" / "modulator.md").read_text(encoding="utf-8"))

    def test_dmd_and_known_lcos_use_engine_and_kit(self):
        sections = self.sections()
        dmd = next(body for title, body in sections.items() if title.startswith("DMD"))
        known = next(body for title, body in sections.items() if "known response" in title)
        for body in (dmd, known):
            self.assertIn("Engine + kit", body)
        self.assertIn("never applies", dmd)
        self.assertNotIn("pip install", dmd + known)

    def test_lc_is_optional_and_linked_absolutely(self):
        sections = self.sections()
        physics = [body for title, body in sections.items() if "liquid-crystal" in title and "(optional)" in title]
        self.assertEqual(len(physics), 1)
        self.assertIn("explicitly", physics[0])
        self.assertIn(self.LC_GUIDE, physics[0])
        for needle in ("to_modulator_model", "--model", "to_phase_response", "--response"):
            self.assertIn(needle, physics[0])


class SingleEntryTests(unittest.TestCase):
    def test_the_entry_is_the_only_skill_file(self):
        found = sorted(path.relative_to(ROOT).as_posix() for folder in ("skills", "templates")
                       if (ROOT / folder).is_dir() for path in (ROOT / folder).rglob("SKILL.md"))
        self.assertEqual(found, ["skills/optical-design/SKILL.md"])


if __name__ == "__main__":
    unittest.main()
