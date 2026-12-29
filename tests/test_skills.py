"""os-optics-kit skills: the one optical-design skill, its validator and index, show, install upgrades and the install
history, and the front matter parser."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from os_optics_kit import _frontmatter as fm
from os_optics_kit import skills
from tests.workflow_fixtures import ROOT, TempDir

ENTRY = """---
name: optical-design
description: Optical design with OS Optics - lens design, light path simulation. 光学设计、镜头设计、光路仿真。
license: MIT
---

# optical-design

Route by task: `commands.md`.
"""

COMMANDS = "# Commands\n\n{links}\n"

REFERENCE = """---
name: {name}
description: Does one thing; use it when that thing is needed.
version: 0.1.0
command: {command}
requires: os-optics>=0.19,<0.20
kind: {kind}
---

# {name}

## When to use

- a

## When not to use

- b

## Inputs

- c

## Outputs

- d

## Minimal example

```
os-optics-kit {name} --help
```

## Limits

- e{extra}

## Version

0.1.0
"""

LEGACY_NAMES = ("candidates", "compare", "contrib-case", "contrib-tool", "edit", "fans", "field", "field-points",
                "image", "import-prescription", "measurements", "modulator", "mtf", "optimize", "plot", "present",
                "render", "report", "run-case", "sensitivity", "sfr", "study", "summary", "sweep", "tolerance", "view",
                "zoom")


def reference(name, command=None, kind="tool", extra=""):
    return REFERENCE.format(name=name, command=command or f"os-optics-kit {name}", kind=kind, extra=extra)


def default_pages():
    """Entry-relative path -> text of a small valid skill: an entry, commands.md, one reference per CLI tool command,
    a subpage of sweep, a workflow and a contribution page."""
    pages = {"SKILL.md": ENTRY}
    for name in skills.tool_commands():
        pages[f"tools/{name}.md"] = reference(name)
    pages["tools/sweep.md"] = reference("sweep", extra="\n- the grid: `tools/sweep/recipe.md`")
    pages["tools/sweep/recipe.md"] = "# sweep: recipe\n\nBack to `tools/sweep.md`.\n"
    pages["workflows/run-case.md"] = reference("run-case", "os-optics-kit cases", "workflow")
    pages["contrib/contrib-tool.md"] = reference("contrib-tool", "os-optics-kit contrib tool", "contribution")
    links = [f"- `{path}`" for path in sorted(pages) if path.count("/") == 1]
    pages["commands.md"] = COMMANDS.format(links="\n".join(links))
    return pages


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8") if isinstance(text, str) else text
    path.write_bytes(data)


def page_path(key):
    """The page path a keyword names: '__' is '/', a final '_md' or '_json' is the suffix, other '_' are '-'
    (``tools__sweep__recipe_md`` -> ``tools/sweep/recipe.md``, ``workflows__run_case_md`` ->
    ``workflows/run-case.md``)."""
    for suffix in ("_md", "_json"):
        if key.endswith(suffix):
            key, extension = key[:-len(suffix)], "." + suffix[1:]
            break
    else:
        extension = ""
    return "/".join(part if part == "SKILL" else part.replace("_", "-") for part in key.split("__")) + extension


def fake_kit(root, pages=None, **changes):
    """A kit root with the skill of ``default_pages()``; ``pages`` replaces them all and each keyword (see
    ``page_path``) adds a page or, with None, removes one."""
    root = Path(root)
    content = dict(default_pages() if pages is None else pages)
    for key, text in changes.items():
        path = page_path(key)
        if text is None:
            content.pop(path, None)
        else:
            content[path] = text
    for path, text in content.items():
        write(root / skills.ENTRY_DIR / path, text)
    return root


def symlink(test, target, link, directory=False):
    """``link`` -> ``target``, or skip the test where symbolic links are not available."""
    try:
        os.symlink(target, link, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        test.skipTest(f"symbolic links are not available here: {exc}")


def call(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = skills.main(argv)
    return code, out.getvalue(), err.getvalue()


def sha(text):
    return hashlib.sha256(text.encode("utf-8") if isinstance(text, str) else text).hexdigest()


def tree(directory):
    """Every path under ``directory`` (links not followed) with the bytes of each regular file."""
    found = {}
    for current, dirs, files in os.walk(directory):
        for name in dirs + files:
            path = Path(current) / name
            key = path.relative_to(directory).as_posix()
            found[key] = path.read_bytes() if path.is_file() and not path.is_symlink() else None
    return found


class RepositorySkillsTests(unittest.TestCase):
    def test_index_is_current_and_the_skill_is_valid(self):
        catalog, problems = skills.collect(ROOT)
        self.assertEqual(problems, [])
        self.assertEqual(catalog["skill"]["name"], skills.ENTRY_NAME)
        code, out, err = call(["index", "--check", "--root", str(ROOT)])
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["status"], "CURRENT")

    def test_exactly_one_skill_file(self):
        self.assertEqual(skills._skill_files(ROOT / "skills"), [f"{skills.ENTRY_NAME}/SKILL.md"])
        self.assertEqual(skills._skill_files(ROOT / "templates"), [])
        self.assertEqual(sorted(p.name for p in (ROOT / "skills").iterdir() if not p.name.startswith(".")),
                         [skills.ENTRY_NAME])

    def test_assembly_handoff_survives_a_clean_selective_install(self):
        with TempDir() as dest:
            name = "optomechanical-assembly"
            result = skills.install(dest, root=ROOT, only=[name])
            self.assertEqual(result["references"], [name])
            entry = dest / skills.ENTRY_NAME
            guide = entry / "guides" / f"{name}.md"
            installed = json.loads((entry / skills.INSTALL_INDEX).read_text(encoding="utf-8"))
            reference, = installed["references"]
            self.assertEqual(reference["name"], name)
            self.assertEqual(reference["path"], guide.relative_to(entry).as_posix())
            self.assertEqual(reference["sha256"], sha(guide.read_bytes()))
            for page in ("SKILL.md", "commands.md"):
                self.assertIn(f"`guides/{name}.md`", (entry / page).read_text(encoding="utf-8"))
            pages = [f"guides/{name}/{topic}.md" for topic in ("board", "receivers", "replan", "verification")]
            self.assertEqual(reference["pages"], pages)
            for path in pages:
                with self.subTest(path=path):
                    self.assertIn(f"`{path}`", guide.read_text(encoding="utf-8"))
                    self.assertEqual((entry / path).read_bytes(), (ROOT / skills.ENTRY_DIR / path).read_bytes())

    def test_solid_check_route_survives_selective_install(self):
        with TempDir() as dest:
            result = skills.install(dest, root=ROOT, only=["mechanical"])
            self.assertEqual(result["references"], ["mechanical"])
            entry = dest / skills.ENTRY_NAME
            for page in ("SKILL.md", "contributed.md"):
                self.assertIn("`tools/mechanical.md`", (entry / page).read_text(encoding="utf-8"))
            tool = (entry / "tools" / "mechanical.md").read_text(encoding="utf-8")
            self.assertIn("os-optics-kit mechanical check", tool)
            self.assertIn("--allow-export", tool)

    def test_every_cli_tool_has_a_reference_within_budget(self):
        catalog, _problems = skills.collect(ROOT)
        by_name = {item["name"]: item for item in catalog["references"]}
        self.assertLessEqual(catalog["skill"]["tokens"], 900)
        self.assertLessEqual(len(catalog["skill"]["description"]), 1024)
        for name in skills.tool_commands():
            with self.subTest(reference=name):
                item = by_name[name]
                self.assertEqual((item["path"], item["kind"], item["command"]),
                                 (f"tools/{name}.md", "tool", f"os-optics-kit {name}"))
                self.assertLessEqual(item["tokens"], 900)
                self.assertLessEqual(len(item["description"]), 300)
        self.assertEqual(by_name["tolerance"]["pages"],
                         ["tools/tolerance/compensation.md", "tools/tolerance/physical-groups.md"])

    def test_redirected_list_and_infrared_guide_are_utf8(self):
        # The infrared guide's description is bilingual: a legacy-codec stdout still receives it as UTF-8.
        for args in (["list"], ["show", "infrared"]):
            with self.subTest(args=args):
                raw = io.BytesIO()
                with io.TextIOWrapper(raw, encoding="ascii") as stream, redirect_stdout(stream):
                    self.assertEqual(skills.main([*args, "--root", str(ROOT)]), 0)
                    stream.flush()
                    self.assertIn("红外镜头设计", raw.getvalue().decode("utf-8"))

    def test_template_is_well_formed(self):
        self.assertEqual(skills.check_template((ROOT / skills.TEMPLATE).read_text(encoding="utf-8")), [])

    def test_packaged_history_covers_every_legacy_skill(self):
        history = skills.load_history()
        self.assertEqual(history["schema"], "os-optics-kit.skill-history")
        self.assertEqual(skills.legacy_names(history), sorted(LEGACY_NAMES))
        for name in LEGACY_NAMES:
            with self.subTest(name=name):
                self.assertTrue(history["legacy"][f"{name}/SKILL.md"])
        self.assertIn("tolerance/compensation.md", history["legacy"])
        self.assertIn("SKILL.md", history["entry"])
        text = skills.PACKAGED_HISTORY.read_text(encoding="utf-8")
        self.assertEqual(text, skills.history_text(history))

    def test_list_and_show(self):
        code, out, _err = call(["list"])
        self.assertEqual(code, 0)
        index = json.loads(out)
        self.assertEqual((index["schema"], index["schema_version"]), ("os-optics-kit.skills", 2))
        self.assertNotIn("\n", out.strip())
        code, out, _err = call(["show"])
        self.assertEqual(code, 0)
        self.assertEqual(out, (ROOT / skills.ENTRY_DIR / "SKILL.md").read_text(encoding="utf-8"))
        code, out, _err = call(["show", "tolerance", "compensation.md"])
        self.assertEqual((code, out), (0, (ROOT / skills.ENTRY_DIR / "tools/tolerance/compensation.md").read_text(
            encoding="utf-8")))
        code, out, _err = call(["show", "tolerance", "SKILL.md"])  # the kit <= 0.6.0 form: the reference page
        self.assertEqual((code, out), (0, (ROOT / skills.ENTRY_DIR / "tools/tolerance.md").read_text(encoding="utf-8")))

    def test_usage_errors_exit_4(self):
        for argv in ([], ["index"], ["index", "--check", "--write"], ["install"], ["nope"]):
            with self.subTest(argv=argv):
                code, out, err = call(argv)
                self.assertEqual((code, out), (4, ""))
                self.assertEqual(json.loads(err)["error"]["code"], "BAD_ARGUMENT")
        code, out, _err = call(["--help"])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("usage: os-optics-kit skills"))


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.root = self._tmp.__enter__()

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def problems(self, **changes):
        shutil.rmtree(self.root / "skills", ignore_errors=True)
        fake_kit(self.root, **changes)
        return skills.collect(self.root)[1]

    def assertProblem(self, expected, **changes):
        found = self.problems(**changes)
        self.assertTrue(any(expected in p for p in found), found)

    def test_valid_kit(self):
        self.assertEqual(self.problems(), [])
        workflow = reference("lens-start", "none", "workflow").replace(
            "requires: os-optics>=0.19,<0.20", "requires: os-optics-lens; os-optics>=0.19,<0.20")
        commands = default_pages()["commands.md"] + "- `workflows/lens-start.md`\n- `guides/infrared.md`\n"
        guide = reference("infrared", "none", "guide").replace("kind: guide\n", "")  # inferred from command none
        self.assertEqual(self.problems(workflows__lens_start_md=workflow, guides__infrared_md=guide,
                                       commands_md=commands), [])

    def test_reference_front_matter_and_fields(self):
        good = reference("sweep", extra="\n- the grid: `tools/sweep/recipe.md`")
        cases = {
            "tools/sweep.md: name 'Sweep' differs": good.replace("name: sweep", "name: Sweep"),
            "missing key 'requires'": good.replace("requires: os-optics>=0.19,<0.20\n", ""),
            "unknown key 'author'": good.replace("kind: tool\n", "kind: tool\nauthor: x\n"),
            "version '1.0' is not": good.replace("version: 0.1.0", "version: 1.0"),
            "kind 'helper' must be": good.replace("kind: tool", "kind: helper"),
            "description is 301 characters": good.replace(
                "description: Does one thing; use it when that thing is needed.", "description: " + "x" * 301),
            "command 'os-optics-kit sweeps' must be": good.replace("command: os-optics-kit sweep",
                                                                  "command: os-optics-kit sweeps"),
            "the engine requirement of this kit": good.replace("os-optics>=0.19,<0.20", "os-optics>=0.12"),
            "front matter: line 1": good[4:],
            "front matter: line 8: duplicate key": good.replace("kind: tool", "kind: tool\nname: sweep"),
            "kind 'workflow' (stated or inferred from its command) must be 'tool'": good.replace("kind: tool",
                                                                                                 "kind: workflow"),
            "command 'none' is only for pages in": good.replace("command: os-optics-kit sweep", "command: none"),
            "missing section '## Limits'": good.replace("## Limits", "## Caveats"),
            "sections out of order": good.replace("## Inputs\n\n- c\n\n## Outputs\n\n- d",
                                                  "## Outputs\n\n- d\n\n## Inputs\n\n- c"),
            "appears more than once": good + "\n## Version\n\nagain\n",
            "tools/sweep.md names the agent host or protocol 'MCP'": good.replace("- e", "- served over MCP"),
            "tools/sweep.md must use LF line endings": good.replace("\n", "\r\n"),
            "tools/sweep.md is 901 tokens": good + "x" * (900 * 4 - len(good) + 1),
        }
        for expected, text in cases.items():
            with self.subTest(expected=expected):
                self.assertProblem(expected, tools__sweep_md=text)

    def test_kind_must_match_the_area(self):
        self.assertProblem("workflows/run-case.md: kind 'guide' (stated or inferred from its command) must be "
                           "'workflow'", workflows__run_case_md=reference("run-case", "os-optics-kit cases", "guide"))
        self.assertProblem("contrib/contrib-tool.md: kind 'tool'", contrib__contrib_tool_md=reference(
            "contrib-tool", "os-optics-kit contrib tool", "tool"))

    def test_budget_boundary(self):
        good = reference("sweep", extra="\n- the grid: `tools/sweep/recipe.md`")
        exact = good + "x" * (900 * 4 - len(good))
        self.assertEqual(fm.token_estimate(exact), 900)
        self.assertEqual(self.problems(tools__sweep_md=exact), [])
        self.assertProblem("budget 900", tools__sweep_md=exact + "x")
        page = "# sweep: recipe\n\n`tools/sweep.md`\n"
        self.assertEqual(self.problems(tools__sweep__recipe_md=page + "x" * (3600 - len(page))), [])
        self.assertProblem("tools/sweep/recipe.md is 901 tokens",
                           tools__sweep__recipe_md=page + "x" * (3601 - len(page)))
        commands = default_pages()["commands.md"]
        self.assertProblem("commands.md is 901 tokens", commands_md=commands + "x" * (3601 - len(commands)))
        self.assertProblem("commands.md names the agent host or protocol 'Claude'", commands_md=commands + "Claude\n")
        self.assertProblem("tools/sweep/recipe.md must use LF", tools__sweep__recipe_md=page.replace("\n", "\r\n"))

    def test_entry_rules(self):
        description = ENTRY.splitlines()[2][len("description: "):]

        def padded(total):
            return ENTRY.replace("description: ", "description: " + "x" * (total - len(description) - 1) + " ", 1)

        cases = {
            "SKILL.md: missing key 'description'": ENTRY.replace(ENTRY.splitlines()[2] + "\n", ""),
            "SKILL.md: unknown key 'version'": ENTRY.replace("license: MIT", "version: 0.1.0"),
            "SKILL.md: name 'optics' and its folder must both be 'optical-design'": ENTRY.replace(
                "name: optical-design", "name: optics"),
            "SKILL.md: description must carry English and Chinese triggers": ENTRY.replace(
                " 光学设计、镜头设计、光路仿真。", ""),
            "SKILL.md: description is 1025 characters, at most 1024": padded(1025),
            "SKILL.md names the agent host or protocol 'Codex'": ENTRY + "Codex\n",
            "SKILL.md must use LF line endings": ENTRY.replace("\n", "\r\n"),
            "SKILL.md is 901 tokens": ENTRY + "x" * (3601 - len(ENTRY)),
            "SKILL.md: front matter": "# no front matter\n\n`commands.md`\n",
        }
        for expected, text in cases.items():
            with self.subTest(expected=expected):
                self.assertProblem(expected, SKILL_md=text)
        self.assertEqual(self.problems(SKILL_md=padded(1024)), [])
        self.assertProblem("no skills/optical-design/SKILL.md", SKILL_md=None)

    def test_links_and_reachability(self):
        self.assertProblem("commands.md refers to tools/nope.md, which is not in skills/optical-design/",
                           commands_md=default_pages()["commands.md"] + "`tools/nope.md`\n")
        self.assertProblem("SKILL.md refers to missing.md", SKILL_md=ENTRY + "`missing.md`\n")
        # other tokens (docs/..., a page path of another tree) are not links
        self.assertEqual(self.problems(SKILL_md=ENTRY + "`docs/en/x.md` `cases/a/b.md`\n"), [])
        self.assertProblem("tools/sweep/recipe.md is not reachable from SKILL.md",
                           tools__sweep_md=reference("sweep"))
        self.assertProblem("extra.md is not reachable from SKILL.md", extra_md="# extra\n")
        self.assertProblem("tools/plot.md is not reachable from SKILL.md: link it as `tools/plot.md` from commands.md "
                           "(or another page reached from SKILL.md)",
                           commands_md=default_pages()["commands.md"].replace("- `tools/plot.md`\n", ""))

    def test_page_names_are_kebab_case(self):
        linked = reference("sweep", extra="\n- the grid: `tools/sweep/recipe.md`\n- notes: `tools/sweep/my_notes.md`")
        self.assertEqual(self.problems(tools__sweep_md=linked), [])  # `tools/sweep/my_notes.md` is not a link token
        for path in ("tools/sweep/my_notes.md", "tools/sweep/Notes.md", "tools/Sweep2/x.md", "workflows/Run.md",
                     "Contributed.md"):
            with self.subTest(path=path):
                shutil.rmtree(self.root / "skills", ignore_errors=True)
                fake_kit(self.root, tools__sweep_md=linked)
                write(self.root / skills.ENTRY_DIR / path, "# notes\n")
                found = skills.collect(self.root)[1]
                self.assertIn(f"{path}: page and folder names are kebab-case ([a-z0-9] words joined by '-', pages "
                              "end in .md), so that a backticked link can reach the page; rename it", found)
                self.assertFalse(any(p.startswith(f"{path} is not reachable") for p in found), found)

    def test_hidden_files_and_links_are_not_pages(self):
        fake_kit(self.root)
        folder = self.root / skills.ENTRY_DIR / "tools" / "sweep"
        write(folder / ".draft.md", "# draft\n")
        self.assertEqual(skills.collect(self.root)[1], [])
        reference_record, _problems = skills.check_reference(folder.with_suffix(".md"))
        self.assertEqual(reference_record["pages"], ["tools/sweep/recipe.md"])
        self.assertEqual(call(["index", "--write", "--root", str(self.root)])[0], 0)
        index = json.loads((self.root / "skills.json").read_text(encoding="utf-8"))
        sweep = next(item for item in index["references"] if item["name"] == "sweep")
        self.assertEqual(sweep["pages"], ["tools/sweep/recipe.md"])
        result = skills.install(self.root / "host", root=self.root, history=skills.empty_history())
        self.assertNotIn("optical-design/tools/sweep/.draft.md", result["written"])
        self.assertFalse((self.root / "host" / "optical-design" / "tools" / "sweep" / ".draft.md").exists())
        symlink(self, folder / "recipe.md", folder / "linked.md")
        reference_record, _problems = skills.check_reference(folder.with_suffix(".md"))
        self.assertEqual(reference_record["pages"], ["tools/sweep/recipe.md"])
        self.assertIn("tools/sweep/linked.md: a symbolic link; the skill folder holds regular files only",
                      skills.collect(self.root)[1])

    def test_contributed_pages_are_entry_root_pages(self):
        commands = default_pages()["commands.md"].replace("- `tools/plot.md`\n", "").replace("- `tools/zoom.md`\n", "")
        commands += "\n## Contributed commands\n\n- `contributed.md`\n"
        contributed = "# Contributed commands\n\n- `tools/plot.md`\n- more: `contributed-2.md`\n"
        second = "# Contributed commands (2)\n\n- `tools/zoom.md`\n"
        self.assertEqual(self.problems(commands_md=commands, contributed_md=contributed, contributed_2_md=second), [])
        self.assertProblem("contributed-2.md is 901 tokens", commands_md=commands, contributed_md=contributed,
                           contributed_2_md=second + "x" * (3601 - len(second)))
        self.assertProblem("contributed-2.md names the agent host", commands_md=commands, contributed_md=contributed,
                           contributed_2_md=second + "Copilot\n")
        self.assertProblem("tools/zoom.md is not reachable from SKILL.md", commands_md=commands,
                           contributed_md=contributed.replace("- more: `contributed-2.md`\n", ""),
                           contributed_2_md=second)
        self.assertEqual(self.problems(commands_md=commands, contributed_md=contributed, contributed_2_md=second), [])
        self.assertEqual(call(["index", "--write", "--root", str(self.root)])[0], 0)
        result = skills.install(self.root / "host", root=self.root, only=["sweep"], history=skills.empty_history())
        self.assertIn("optical-design/contributed.md", result["written"])
        self.assertIn("optical-design/contributed-2.md", result["written"])
        self.assertEqual(result["references"], ["sweep"])

    def test_layout(self):
        self.assertProblem("skills/optical-design/tools/sweep/SKILL.md: a second SKILL.md",
                           tools__sweep__SKILL_md="# x\n")
        write(self.root / "skills" / "infrared-design" / "SKILL.md", reference("infrared-design", "none", "guide"))
        found = skills.collect(self.root)[1]
        self.assertIn("skills/infrared-design/SKILL.md: a second SKILL.md; the kit ships exactly one, "
                      "skills/optical-design/SKILL.md (other pages are <area>/<name>.md)", found)
        self.assertTrue(any(p.startswith("skills/infrared-design: only skills/optical-design/") for p in found))
        shutil.rmtree(self.root / "skills" / "infrared-design")
        write(self.root / "templates" / "SKILL.md", "x\n")
        self.assertProblem("templates/SKILL.md: the templates hold no SKILL.md")
        (self.root / "templates" / "SKILL.md").unlink()
        self.assertProblem("tools/sweep/example.json: only Markdown pages", tools__sweep__example_json="{}\n")
        self.assertProblem("notes/a.md: notes/ is not an area", notes__a_md="# a\n")
        self.assertProblem("tools/a/b/c.md: too deep", tools__a__b__c_md="# c\n")
        self.assertProblem("tools/ghost/page.md: subpage without a reference page tools/ghost.md",
                           tools__ghost__page_md="# p\n")
        self.assertProblem("tools/sweep.md: name 'sweep' is also guides/sweep.md; names are unique across areas",
                           guides__sweep_md=reference("sweep", "none", "guide"),
                           commands_md=default_pages()["commands.md"] + "`guides/sweep.md`\n")

    def test_missing_tool_reference(self):
        commands = default_pages()["commands.md"].replace("- `tools/plot.md`\n", "")
        self.assertEqual(self.problems(tools__plot_md=None, commands_md=commands),
                         ["CLI tool command 'plot' has no reference page tools/plot.md"])
        self.assertProblem("tools/plot.md: command must be 'os-optics-kit plot', got 'os-optics-kit plot bars'",
                           tools__plot_md=reference("plot", "os-optics-kit plot bars"))

    def test_template(self):
        template = reference("{{name}}").replace("## Limits", "## Caveats")
        write(self.root / skills.TEMPLATE, template)
        self.assertProblem("templates/reference.md: missing section '## Limits'")
        write(self.root / skills.TEMPLATE, "no front matter\n")
        self.assertProblem("templates/reference.md: front matter")

    def test_check_reference_helper(self):
        fake_kit(self.root)
        page = self.root / skills.ENTRY_DIR / "tools" / "sweep.md"
        entry, problems = skills.check_reference(page)
        self.assertEqual(problems, [])
        self.assertEqual((entry["path"], entry["kind"], entry["pages"]),
                         ("tools/sweep.md", "tool", ["tools/sweep/recipe.md"]))
        _entry, problems = skills.check_reference(page, "workflow")
        self.assertTrue(any("must be 'workflow'" in p for p in problems), problems)


class IndexTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.root = fake_kit(self._tmp.__enter__())

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def index(self, mode):
        code, out, _err = call(["index", mode, "--root", str(self.root)])
        return code, json.loads(out)

    def test_write_then_check_then_stale(self):
        self.assertEqual(self.index("--check")[1]["status"], "STALE")
        code, result = self.index("--write")
        self.assertEqual((code, result["status"], result["history"]), (0, "WRITTEN", None))
        self.assertEqual(self.index("--write")[1]["status"], "UNCHANGED")
        self.assertEqual(self.index("--check"), (0, {"status": "CURRENT", "skill": "optical-design",
                                                    "references": len(skills.tool_commands()) + 2,
                                                    "path": (self.root / "skills.json").as_posix(),
                                                    "history": None}))
        written = (self.root / "skills.json").read_bytes()
        self.assertNotIn(b"\r", written)
        index = json.loads(written)
        self.assertEqual(list(index), ["schema", "schema_version", "kit_version", "token_estimate", "budgets",
                                       "skill", "references", "files"])
        self.assertEqual(index["budgets"], {"SKILL.md": 900, "AGENT_GUIDE.md": 1500, "CASE.md": 700})
        entry = index["skill"]
        self.assertEqual({k: entry[k] for k in ("name", "dir", "path")},
                         {"name": "optical-design", "dir": "skills/optical-design", "path": "SKILL.md"})
        self.assertEqual(entry["sha256"], sha(ENTRY))
        self.assertEqual(entry["tokens"], fm.token_estimate(ENTRY))
        sweep = next(item for item in index["references"] if item["name"] == "sweep")
        self.assertEqual(list(sweep), ["name", "kind", "description", "version", "command", "requires", "path",
                                       "pages", "tokens", "sha256"])
        self.assertEqual((sweep["path"], sweep["pages"]), ("tools/sweep.md", ["tools/sweep/recipe.md"]))
        names = [item["name"] for item in index["references"]]
        self.assertEqual(names, sorted(names))
        paths = [item["path"] for item in index["files"]]
        self.assertEqual(paths, sorted(default_pages()))
        self.assertEqual(list(index["files"][0]), ["path", "sha256", "tokens"])
        path = self.root / skills.ENTRY_DIR / "tools" / "sweep.md"
        write(path, path.read_text(encoding="utf-8").replace("- e", "- f"))
        code, result = self.index("--check")
        self.assertEqual((code, result["status"]), (1, "STALE"))

    def test_invalid_skill_is_refused_and_nothing_is_written(self):
        fake_kit(self.root, tools__sweep_md=reference("other", "os-optics-kit sweep"))
        code, result = self.index("--write")
        self.assertEqual((code, result["status"]), (1, "INVALID"))
        self.assertFalse((self.root / "skills.json").exists())

    def test_history_is_maintained_in_a_checkout(self):
        package = self.root / "tools" / "os_optics_kit"
        package.mkdir(parents=True)
        history_file = package / skills.HISTORY_FILE
        code, result = self.index("--check")
        self.assertEqual((code, result["history"]), (1, history_file.as_posix()))
        self.assertTrue(any(f"{skills.HISTORY_FILE} is missing" in p for p in result["problems"]))
        self.assertEqual(self.index("--write")[1]["written"], [(self.root / "skills.json").as_posix(),
                                                               history_file.as_posix()])
        history = skills.load_history(history_file)
        self.assertEqual(history["entry"]["SKILL.md"], [sha(ENTRY)])
        self.assertEqual(history["legacy"], {})
        self.assertEqual(self.index("--check")[1]["status"], "CURRENT")
        # a new page version: skills.json and the history are stale; --write keeps the old hash too
        old = (self.root / skills.ENTRY_DIR / "commands.md").read_bytes()
        write(self.root / skills.ENTRY_DIR / "commands.md", old + b"\nmore\n")
        result = self.index("--check")[1]
        self.assertEqual(len(result["problems"]), 2, result)
        self.index("--write")
        self.assertEqual(skills.load_history(history_file)["entry"]["commands.md"],
                         sorted([sha(old), sha(old + b"\nmore\n")]))
        # a history file that lacks a current hash is stale even when skills.json is current
        history_file.write_text(skills.history_text(skills.empty_history()), encoding="utf-8")
        result = self.index("--check")[1]
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(len(result["problems"]), 1)


class ShowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = TempDir()
        cls.root = fake_kit(cls._tmp.__enter__())
        assert call(["index", "--write", "--root", str(cls.root)])[0] == 0

    @classmethod
    def tearDownClass(cls):
        cls._tmp.__exit__(None, None, None)

    def show(self, *argv):
        code, out, err = call(["show", *argv, "--root", str(self.root)])
        return code, out, (json.loads(err)["error"] if err else None)

    def page(self, path):
        return (self.root / skills.ENTRY_DIR / path).read_text(encoding="utf-8")

    def test_list(self):
        code, out, _err = call(["list", "--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), json.loads((self.root / "skills.json").read_text(encoding="utf-8")))
        self.assertNotIn("\n", out.strip())

    def test_compatible_forms(self):
        forms = [((), "SKILL.md"), (("optical-design",), "SKILL.md"), (("sweep",), "tools/sweep.md"),
                 (("sweep", "recipe.md"), "tools/sweep/recipe.md"),
                 (("sweep", "tools/sweep/recipe.md"), "tools/sweep/recipe.md"),
                 (("commands.md",), "commands.md"), (("workflows/run-case.md",), "workflows/run-case.md"),
                 (("tools/sweep/recipe.md",), "tools/sweep/recipe.md"),
                 (("optical-design", "commands.md"), "commands.md"), (("contrib-tool",), "contrib/contrib-tool.md"),
                 (("sweep", "SKILL.md"), "tools/sweep.md"), (("sweep", "sweep.md"), "tools/sweep.md"),
                 (("sweep", "tools/sweep.md"), "tools/sweep.md"),
                 (("contrib-tool", "SKILL.md"), "contrib/contrib-tool.md")]
        for argv, path in forms:
            with self.subTest(argv=argv):
                self.assertEqual(self.show(*argv), (0, self.page(path), None))

    def test_errors(self):
        for argv, code in ((("nope",), "SKILL_UNKNOWN"), (("sweep", "nope.md"), "PAGE_UNKNOWN"),
                           (("../x.md",), "PAGE_UNKNOWN"), (("../skills.json",), "PAGE_UNKNOWN"),
                           (("tools/../SKILL.md",), "PAGE_UNKNOWN"), (("sweep", "../../SKILL.md"), "PAGE_UNKNOWN"),
                           (("sweep", "tools/plot.md"), "PAGE_UNKNOWN"), (("nope.md",), "PAGE_UNKNOWN"),
                           (("commands.md", "x.md"), "BAD_ARGUMENT"), (("optical-design", "x.md"), "PAGE_UNKNOWN")):
            with self.subTest(argv=argv):
                result, out, error = self.show(*argv)
                self.assertEqual((result, out, error["code"]), (4, "", code))
        error = self.show("nope")[2]
        self.assertEqual(error["known"][0], "optical-design")
        self.assertIn("sweep", error["known"])
        self.assertEqual(self.show("sweep", "nope.md")[2]["known"], ["recipe.md"])

    def test_old_index_is_refused(self):
        with TempDir() as tmp:
            (tmp / "skills.json").write_text('{"schema": "os-optics-kit.skills", "schema_version": 1}\n',
                                             encoding="utf-8")
            code, _out, err = call(["show", "sweep", "--root", str(tmp)])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "INDEX_STALE"))


class InstallTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        # a packaged-data layout (as in the wheel's os_optics_kit/_data): skills/ and skills.json
        self.root = self.kit("v1")
        self.dest = self.tmp / "dest"
        self.history = skills.empty_history()

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def kit(self, name, **changes):
        root = fake_kit(self.tmp / name, **changes)
        self.assertEqual(call(["index", "--write", "--root", str(root)])[0], 0)
        return root

    def install(self, root=None, **options):
        options.setdefault("history", self.history)
        return skills.install(self.dest, root=root or self.root, **options)

    def refused(self, root=None, **options):
        with self.assertRaises(skills.SkillsError) as caught:
            self.install(root, **options)
        return caught.exception

    def entry_files(self):
        return sorted(p.relative_to(self.dest / "optical-design").as_posix()
                      for p in (self.dest / "optical-design").rglob("*") if p.is_file())

    def test_clean_install_has_exactly_one_skill_file(self):
        result = self.install()
        self.assertEqual(result["status"], "INSTALLED")
        self.assertEqual(sorted(p.relative_to(self.dest).as_posix() for p in self.dest.rglob("SKILL.md")),
                         ["optical-design/SKILL.md"])
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ["optical-design"])
        self.assertEqual(self.entry_files(), sorted([*default_pages(), "index.json"]))
        self.assertEqual((result["skill"], result["entry"]), ("optical-design", "optical-design/SKILL.md"))
        self.assertEqual(result["references"], sorted(result["references"]))
        self.assertEqual(result["written"], [f"optical-design/{p}" for p in [*sorted(default_pages()), "index.json"]])
        for key in ("upgraded", "unchanged", "overwritten", "removed", "kept", "legacy_removed", "legacy_kept",
                    "warnings"):
            self.assertEqual(result[key], [], key)
        index = json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["installed_by"].split()[0], "os-optics-kit")
        self.assertEqual(index["skill"]["dir"], ".")
        source = json.loads((self.root / "skills.json").read_text(encoding="utf-8"))
        self.assertEqual(index["files"], source["files"])
        self.assertEqual(index["references"], source["references"])
        for item in index["files"]:
            self.assertEqual(sha((self.dest / "optical-design" / item["path"]).read_bytes()), item["sha256"])
        again = self.install()
        self.assertEqual((again["status"], again["written"], again["upgraded"]), ("UNCHANGED", [], []))
        self.assertIn("optical-design/index.json", again["unchanged"])

    def test_only_is_additive(self):
        result = self.install(only=["sweep"])
        self.assertEqual(result["references"], ["sweep"])
        self.assertEqual(self.entry_files(), ["SKILL.md", "commands.md", "index.json", "tools/sweep.md",
                                              "tools/sweep/recipe.md"])
        result = self.install(only=["plot", "plot"])
        self.assertEqual(result["references"], ["plot"])  # only what was named is written and reported
        self.assertEqual(result["written"], ["optical-design/tools/plot.md"])
        self.assertEqual(result["upgraded"], ["optical-design/index.json"])
        index = json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual([item["name"] for item in index["references"]], ["plot", "sweep"])
        self.assertNotIn("tools/zoom.md", [item["path"] for item in index["files"]])
        result = self.install()
        self.assertEqual(len(result["references"]), len(skills.tool_commands()) + 2)
        self.assertEqual(self.entry_files(), sorted([*default_pages(), "index.json"]))
        exc = self.refused(only=["sweep", "nope"])
        self.assertEqual(exc.code, "SKILL_UNKNOWN")
        self.assertIn("candidates", exc.details["known"])
        self.assertNotIn("nope", exc.details["known"])

    def test_only_never_touches_unnamed_references(self):
        self.install()
        sweep = self.dest / "optical-design" / "tools" / "sweep.md"
        write(sweep, sweep.read_text(encoding="utf-8") + "my tweak\n")
        write(self.dest / "optical-design" / "tools" / "sweep" / "mine.md", "my notes\n")
        before = tree(self.dest)
        for force in (False, True):
            with self.subTest(force=force):
                result = self.install(only=["tolerance"], force=force)
                self.assertEqual((result["status"], result["references"]), ("UNCHANGED", ["tolerance"]))
                self.assertEqual((result["overwritten"], result["kept"], result["removed"]), ([], [], []))
                self.assertFalse(any("sweep" in label for key in ("written", "upgraded", "unchanged") for label in
                                     result[key]), result)
                self.assertEqual(tree(self.dest), before)
        # the edited reference is still recorded as the kit wrote it: a full install refuses to overwrite it
        exc = self.refused()
        self.assertEqual(exc.details["paths"], ["optical-design/tools/sweep.md"])

    def test_only_carries_earlier_references_across_kit_versions(self):
        v1 = self.kit("v1b", tools__sweep__old_md="# old\n",
                      commands_md=default_pages()["commands.md"] + "`tools/sweep/old.md`\n")
        self.install(v1, only=["sweep", "plot"])
        v1_index = json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))
        v2 = self.kit("v2", tools__sweep_md=reference("sweep", extra="\n- new: `tools/sweep/recipe.md`"),
                      tools__plot_md=reference("plot", extra="\n- v2"))
        result = self.install(v2, only=["plot"])
        self.assertEqual(result["references"], ["plot"])
        self.assertEqual(result["upgraded"], ["optical-design/commands.md", "optical-design/tools/plot.md",
                                              "optical-design/index.json"])
        self.assertEqual(result["removed"], [])
        # sweep (installed earlier, not named) keeps its v1 files, including the subpage v2 dropped
        for path in ("tools/sweep.md", "tools/sweep/old.md"):
            self.assertEqual((self.dest / "optical-design" / path).read_bytes(),
                             (v1 / skills.ENTRY_DIR / path).read_bytes())
        index = json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual([item["name"] for item in index["references"]], ["plot", "sweep"])
        old_sweep = next(item for item in v1_index["references"] if item["name"] == "sweep")
        self.assertIn(old_sweep, index["references"])
        recorded = {item["path"]: item for item in index["files"]}
        for item in v1_index["files"]:
            if item["path"].startswith("tools/sweep"):
                self.assertEqual(recorded[item["path"]], item)
        self.assertEqual([item["path"] for item in index["files"]], sorted(recorded))
        # a full install then upgrades sweep (its v1 files are kit-owned per the carried records)
        result = self.install(v2)
        self.assertIn("optical-design/tools/sweep.md", result["upgraded"])
        self.assertEqual(result["removed"], ["optical-design/tools/sweep/old.md"])

    def test_dest_inside_an_installed_skill_is_refused(self):
        self.install()
        here = Path.cwd()
        try:
            entry = self.dest / "optical-design"
            for folder, relative in ((entry, "."), (entry / "tools", ".."), (entry / "tools", "."),
                                     (self.dest, "optical-design/tools/../tools")):
                with self.subTest(folder=folder, dest=relative):
                    os.chdir(folder)
                    before = tree(self.dest)
                    for dry_run in (True, False):
                        with self.assertRaises(skills.SkillsError) as caught:
                            skills.install(relative, root=self.root, history=self.history, dry_run=dry_run)
                        self.assertEqual(caught.exception.code, "DEST_IS_SKILL_FOLDER")
                    self.assertEqual(tree(self.dest), before)
        finally:
            os.chdir(here)
        self.assertEqual(sorted(p.relative_to(self.dest).as_posix() for p in self.dest.rglob("SKILL.md")),
                         ["optical-design/SKILL.md"])

    def test_links_inside_the_skill_folder_are_never_followed(self):
        self.install()
        elsewhere = self.tmp / "elsewhere"
        tools = self.dest / "optical-design" / "tools"
        shutil.copytree(tools, elsewhere / "tools")
        shutil.rmtree(tools)
        symlink(self, elsewhere / "tools", tools, directory=True)
        outside = tree(elsewhere)
        before = tree(self.dest)
        for options in ({}, {"force": True}, {"dry_run": True}, {"only": ["sweep"]}):
            with self.subTest(**options):
                exc = self.refused(**options)
                self.assertEqual(exc.code, "DEST_PATH_NOT_A_DIRECTORY")
                self.assertIn("is a symbolic link, a junction or not a directory", str(exc))
                self.assertEqual((tree(elsewhere), tree(self.dest)), (outside, before))
        # a dangling link to a subpage folder: refused before anything is written
        tools.unlink()
        shutil.copytree(elsewhere / "tools", tools)
        shutil.rmtree(tools / "sweep")
        symlink(self, self.tmp / "missing", tools / "sweep", directory=True)
        before = tree(self.dest)
        self.assertEqual(self.refused().code, "DEST_PATH_NOT_A_DIRECTORY")
        self.assertEqual(self.refused(dry_run=True).code, "DEST_PATH_NOT_A_DIRECTORY")
        self.assertEqual(tree(self.dest), before)
        # --only plot does not pass through tools/sweep: it proceeds and leaves the link alone
        result = self.install(only=["plot"])
        self.assertEqual(result["kept"], [])
        self.assertTrue((tools / "sweep").is_symlink())
        # the entry folder itself as a link
        shutil.rmtree(self.dest)
        self.dest.mkdir()
        (elsewhere / "entry").mkdir()
        symlink(self, elsewhere / "entry", self.dest / "optical-design", directory=True)
        self.assertEqual(self.refused().code, "DEST_PATH_NOT_A_DIRECTORY")
        self.assertEqual(list((elsewhere / "entry").iterdir()), [])

    def test_modified_kit_file_is_refused_without_force(self):
        self.install()
        changed = self.dest / "optical-design" / "tools" / "sweep.md"
        changed.write_text("my edit\n", encoding="utf-8")
        write(self.dest / "optical-design" / "notes.md", "mine\n")
        before = tree(self.dest)
        exc = self.refused()
        self.assertEqual((exc.code, exc.details["paths"]), ("DEST_FILE_DIFFERS", ["optical-design/tools/sweep.md"]))
        self.assertEqual(tree(self.dest), before)
        exc = self.refused(dry_run=True)
        self.assertEqual(exc.code, "DEST_FILE_DIFFERS")
        result = self.install(force=True)
        self.assertEqual((result["status"], result["overwritten"]), ("INSTALLED", ["optical-design/tools/sweep.md"]))
        self.assertEqual(result["kept"], ["optical-design/notes.md"])
        self.assertEqual(changed.read_bytes(), (self.root / skills.ENTRY_DIR / "tools/sweep.md").read_bytes())
        self.assertEqual((self.dest / "optical-design" / "notes.md").read_text(encoding="utf-8"), "mine\n")

    def test_foreign_index_file_is_refused(self):
        write(self.dest / "optical-design" / "index.json", '{"mine": true}\n')
        exc = self.refused()
        self.assertEqual((exc.code, exc.details["paths"]), ("DEST_FILE_DIFFERS", ["optical-design/index.json"]))
        self.assertEqual(self.entry_files(), ["index.json"])
        result = self.install(force=True)
        self.assertEqual(result["overwritten"], ["optical-design/index.json"])
        self.assertEqual(json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))["schema"],
                         "os-optics-kit.skills")

    def test_dry_run_writes_nothing(self):
        result = self.install(dry_run=True)
        self.assertEqual(result["status"], "PLANNED")
        self.assertFalse(self.dest.exists())
        self.assertIn("optical-design/SKILL.md", result["written"])
        self.install()
        changed = self.dest / "optical-design" / "commands.md"
        changed.write_bytes(changed.read_bytes().replace(b"\n", b"\r\n"))
        before = tree(self.dest)
        result = self.install(dry_run=True)
        self.assertEqual((result["status"], result["upgraded"]), ("PLANNED", ["optical-design/commands.md"]))
        self.assertEqual(tree(self.dest), before)

    def test_upgrade_between_entry_versions(self):
        v1 = self.kit("v1b", tools__sweep__old_md="# old\n",
                      commands_md=default_pages()["commands.md"] + "`tools/sweep/old.md`\n")
        self.install(v1)
        write(self.dest / "optical-design" / "tools" / "sweep" / "mine.md", "my notes\n")
        v2 = self.kit("v2", tools__sweep_md=reference("sweep", extra="\n- new: `tools/sweep/recipe.md`"))
        result = self.install(v2)
        self.assertEqual(result["status"], "INSTALLED")
        self.assertEqual(result["upgraded"], ["optical-design/commands.md", "optical-design/tools/sweep.md",
                                              "optical-design/index.json"])
        self.assertEqual(result["removed"], ["optical-design/tools/sweep/old.md"])
        self.assertEqual(result["kept"], ["optical-design/tools/sweep/mine.md"])
        self.assertFalse((self.dest / "optical-design" / "tools" / "sweep" / "old.md").exists())
        self.assertEqual((self.dest / "optical-design" / "tools/sweep.md").read_bytes(),
                         (v2 / skills.ENTRY_DIR / "tools/sweep.md").read_bytes())
        # without an installed index.json, the packaged history recognises the kit's earlier pages
        shutil.rmtree(self.dest)
        self.install(v1)
        (self.dest / "optical-design" / "index.json").unlink()
        exc = self.refused(v2)
        self.assertEqual(exc.details["paths"], ["optical-design/commands.md", "optical-design/tools/sweep.md"])
        files = json.loads((v1 / "skills.json").read_text(encoding="utf-8"))["files"]
        self.history = skills.merge_history(None, entry={item["path"]: item["sha256"] for item in files})
        result = self.install(v2)
        self.assertEqual(result["removed"], ["optical-design/tools/sweep/old.md"])
        self.assertEqual(result["written"], ["optical-design/index.json"])
        # an emptied subpage folder is removed
        v3 = self.kit("v3", tools__sweep__recipe_md=None, tools__sweep_md=reference("sweep"))
        result = self.install(v3)
        self.assertEqual(result["removed"], ["optical-design/tools/sweep/recipe.md"])
        self.assertFalse((self.dest / "optical-design" / "tools" / "sweep").exists())

    def legacy(self):
        """A kit <= 0.6.0 install in DEST and the history that records its files."""
        sweep, compare, plot = reference("sweep"), "# sweep: compare\n", reference("plot")
        self.history = skills.merge_history(None, legacy={
            "sweep/SKILL.md": sha(sweep), "sweep/compare.md": sha(compare), "plot/SKILL.md": sha(plot),
            "edit/SKILL.md": sha(reference("edit")), "view/SKILL.md": sha(reference("view")),
            "zoom/SKILL.md": sha(reference("zoom"))})
        write(self.dest / "sweep" / "SKILL.md", sweep)
        write(self.dest / "sweep" / "compare.md", compare.replace("\n", "\r\n"))  # a CRLF copy is still the kit's
        write(self.dest / "plot" / "SKILL.md", plot)
        write(self.dest / "plot" / "notes.md", "mine\n")
        write(self.dest / "edit" / "SKILL.md", "# my own edit skill\n")
        write(self.tmp / "elsewhere" / "view" / "SKILL.md", reference("view"))
        os.symlink(self.tmp / "elsewhere" / "view", self.dest / "view", target_is_directory=True)
        write(self.dest / "zoom" / "SKILL.md", reference("zoom"))
        os.symlink(self.tmp / "elsewhere" / "view" / "SKILL.md", self.dest / "zoom" / "linked.md")
        write(self.dest / "other-skill" / "SKILL.md", "# another host skill\n")

    def test_legacy_upgrade(self):
        self.legacy()
        write(self.dest / "skills.json", json.dumps({"schema": "os-optics-kit.skills", "schema_version": 1,
                                                     "skills": [{"name": "sweep"}, {"name": "plot"}]}))
        result = self.install()
        self.assertEqual(result["legacy_removed"], ["sweep"])
        self.assertFalse((self.dest / "sweep").exists())
        self.assertEqual(result["legacy_kept"], [
            {"name": "plot", "paths": ["plot/notes.md"]},
            {"name": "zoom", "paths": ["zoom/linked.md"]},
            {"name": "skills.json", "paths": ["skills.json"], "remaining": ["plot"]}])
        self.assertEqual([w["code"] for w in result["warnings"]],
                         ["LEGACY_SKILL_KEPT", "LEGACY_SKILL_KEPT", "LEGACY_INDEX_KEPT"])
        self.assertEqual((self.dest / "plot" / "SKILL.md").read_text(encoding="utf-8"), reference("plot"))
        self.assertEqual((self.dest / "edit" / "SKILL.md").read_text(encoding="utf-8"), "# my own edit skill\n")
        self.assertTrue((self.dest / "view").is_symlink())
        self.assertTrue((self.tmp / "elsewhere" / "view" / "SKILL.md").is_file())
        self.assertTrue((self.dest / "zoom" / "linked.md").is_symlink())
        self.assertTrue((self.dest / "other-skill" / "SKILL.md").is_file())
        self.assertTrue((self.dest / "skills.json").is_file())
        self.assertTrue((self.dest / "optical-design" / "SKILL.md").is_file())

    def test_legacy_folder_listed_by_the_old_index_is_reported_even_without_kit_files(self):
        # edit/ holds only a user-modified SKILL.md: no kit-owned file, but the old kit index lists it, so it is an
        # earlier kit install the user changed (kept whole and reported), not a foreign skill that shares the name
        self.legacy()
        write(self.dest / "skills.json", json.dumps({"schema": "os-optics-kit.skills", "schema_version": 1,
                                                     "skills": [{"name": "sweep"}, {"name": "edit"}]}))
        result = self.install()
        self.assertIn({"name": "edit", "paths": ["edit/SKILL.md"]}, result["legacy_kept"])
        self.assertIn({"name": "skills.json", "paths": ["skills.json"], "remaining": ["edit"]}, result["legacy_kept"])
        self.assertEqual((self.dest / "edit" / "SKILL.md").read_text(encoding="utf-8"), "# my own edit skill\n")
        self.assertIn("LEGACY_SKILL_KEPT", [w["code"] for w in result["warnings"] if w["name"] == "edit"])

    def test_legacy_index_is_removed_when_its_skills_are_gone(self):
        self.legacy()
        index = {"schema": "os-optics-kit.skills", "schema_version": 1, "skills": [{"name": "sweep"}]}
        write(self.dest / "skills.json", json.dumps(index))
        before = tree(self.dest)
        planned = self.install(dry_run=True)
        self.assertEqual(tree(self.dest), before)
        self.assertEqual((planned["status"], planned["legacy_removed"]), ("PLANNED", ["sweep", "skills.json"]))
        result = self.install()
        self.assertEqual(result["legacy_removed"], ["sweep", "skills.json"])
        self.assertFalse((self.dest / "skills.json").exists())
        # a foreign skills.json is never touched
        write(self.dest / "skills.json", '{"mine": true}\n')
        result = self.install()
        self.assertEqual((result["status"], result["legacy_removed"]), ("UNCHANGED", []))
        self.assertTrue((self.dest / "skills.json").is_file())

    def test_only_on_a_legacy_install_keeps_its_references(self):
        self.legacy()
        write(self.dest / "skills.json", json.dumps({"schema": "os-optics-kit.skills", "schema_version": 1,
                                                     "skills": [{"name": "sweep"}, {"name": "plot"},
                                                                {"name": "view"}]}))
        result = self.install(only=["tolerance"])
        # sweep (removed), plot and zoom (kept) and view (listed) migrate; edit is a foreign skill
        self.assertEqual(result["references"], ["plot", "sweep", "tolerance", "view", "zoom"])
        self.assertEqual(result["legacy_removed"], ["sweep"])
        self.assertEqual(self.entry_files(), ["SKILL.md", "commands.md", "index.json", "tools/plot.md",
                                              "tools/sweep.md", "tools/sweep/recipe.md", "tools/tolerance.md",
                                              "tools/view.md", "tools/zoom.md"])
        # with the entry's index.json in place, --only adds to it again
        result = self.install(only=["edit"])
        self.assertEqual(result["references"], ["edit"])
        index = json.loads((self.dest / "optical-design" / "index.json").read_text(encoding="utf-8"))
        self.assertEqual([item["name"] for item in index["references"]],
                         ["edit", "plot", "sweep", "tolerance", "view", "zoom"])

    def test_only_a_kit_060_skills_json_is_a_legacy_index(self):
        current = (self.root / "skills.json").read_text(encoding="utf-8")  # schema_version 2: never touched
        for text in (current, '{"schema": "os-optics-kit.skills", "schema_version": 1}\n',
                     '{"schema": "os-optics-kit.skills", "schema_version": 3, "skills": []}\n',
                     '{"schema": "os-optics-kit.skills", "schema_version": true, "skills": []}\n',
                     '{"schema": "os-optics-kit.skills", "skills": {"sweep": 1}}\n'):
            with self.subTest(text=text[:60]):
                shutil.rmtree(self.dest, ignore_errors=True)
                write(self.dest / "skills.json", text)
                for dry_run in (True, False):
                    result = self.install(dry_run=dry_run)
                    self.assertEqual((result["legacy_removed"], result["legacy_kept"], result["warnings"]),
                                     ([], [], []))
                self.assertEqual((self.dest / "skills.json").read_text(encoding="utf-8"), text)
        # a schema_version-less document with a skills list is a kit <= 0.6.0 index
        shutil.rmtree(self.dest)
        write(self.dest / "skills.json", '{"schema": "os-optics-kit.skills", "skills": [{"name": "sweep"}]}\n')
        self.assertEqual(self.install()["legacy_removed"], ["skills.json"])
        self.assertFalse((self.dest / "skills.json").exists())

    def test_destination_errors(self):
        exc = self.refused(only=["nope"])
        self.assertEqual(exc.code, "SKILL_UNKNOWN")
        self.assertFalse(self.dest.exists())
        write(self.dest / "optical-design", "a file")
        self.assertEqual(self.refused().code, "DEST_PATH_NOT_A_DIRECTORY")
        (self.dest / "optical-design").unlink()
        write(self.dest / "optical-design" / "tools", "a file")
        self.assertEqual(self.refused().code, "DEST_PATH_NOT_A_DIRECTORY")
        shutil.rmtree(self.dest / "optical-design")
        (self.dest / "optical-design" / "tools" / "sweep.md").mkdir(parents=True)
        self.assertEqual(self.refused().code, "DEST_PATH_NOT_A_FILE")
        shutil.rmtree(self.dest)
        self.install()
        with self.assertRaises(skills.SkillsError) as caught:
            skills.install(self.dest / "optical-design", root=self.root, history=self.history)
        self.assertEqual(caught.exception.code, "DEST_IS_SKILL_FOLDER")
        shutil.rmtree(self.dest)
        write(self.dest, "a file")
        self.assertEqual(self.refused().code, "DEST_NOT_A_DIRECTORY")

    def test_command_line(self):
        code, out, _err = call(["install", "--dest", str(self.dest), "--root", str(self.root), "--dry-run"])
        self.assertEqual((code, json.loads(out)["status"]), (0, "PLANNED"))
        self.assertFalse(self.dest.exists())
        code, out, _err = call(["install", "--dest", str(self.dest), "--root", str(self.root), "--only", "sweep"])
        self.assertEqual((code, json.loads(out)["references"]), (0, ["sweep"]))
        (self.dest / "optical-design" / "SKILL.md").write_text("mine\n", encoding="utf-8")
        code, out, err = call(["install", "--dest", str(self.dest), "--root", str(self.root)])
        self.assertEqual((code, out, json.loads(err)["error"]["code"]), (4, "", "DEST_FILE_DIFFERS"))
        code, out, _err = call(["install", "--dest", str(self.dest), "--root", str(self.root), "--force"])
        self.assertEqual((code, json.loads(out)["overwritten"]), (0, ["optical-design/SKILL.md"]))


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class HistoryScriptTests(unittest.TestCase):
    def test_seed_from_git(self):
        with TempDir() as repo:
            def git(*args):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                                "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)

            git("init", "--quiet")
            write(repo / "skills" / "sweep" / "SKILL.md", "v1\n")
            write(repo / "skills" / "sweep" / "compare.md", "c\r\n")
            git("add", "-A")
            git("commit", "--quiet", "-m", "one")
            write(repo / "skills" / "sweep" / "SKILL.md", "v2\n")
            git("add", "-A")
            git("commit", "--quiet", "-m", "two")
            git("rm", "--quiet", "-r", "skills")
            write(repo / "skills" / "optical-design" / "SKILL.md", "entry 1\n")
            git("add", "-A")
            git("commit", "--quiet", "-m", "three")
            write(repo / "skills" / "optical-design" / "SKILL.md", "entry 2\n")  # working tree only
            (repo / "tools" / "os_optics_kit").mkdir(parents=True)
            script = [sys.executable, str(ROOT / "scripts" / "skill_history.py"), "--repo", str(repo), "--rev",
                      "HEAD"]
            check = subprocess.run([*script, "--check"], capture_output=True, text=True)
            self.assertEqual((check.returncode, json.loads(check.stdout)["status"]), (1, "STALE"), check.stderr)
            done = subprocess.run([*script, "--write"], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["status"], "WRITTEN")
            history = skills.load_history(repo / "tools" / "os_optics_kit" / skills.HISTORY_FILE)
            self.assertEqual(history["legacy"], {"sweep/SKILL.md": sorted([sha("v1\n"), sha("v2\n")]),
                                                 "sweep/compare.md": [sha("c\n")]})
            self.assertEqual(history["entry"], {"SKILL.md": sorted([sha("entry 1\n"), sha("entry 2\n")])})
            self.assertEqual(subprocess.run([*script, "--check"], capture_output=True).returncode, 0)


class FrontMatterTests(unittest.TestCase):
    def test_parse_and_body(self):
        fields, body = fm.split("---\nname: a\ndescription: x: y, z\n---\n# A\n\n## One\n")
        self.assertEqual(fields, {"name": "a", "description": "x: y, z"})
        self.assertEqual(body, "# A\n\n## One\n")
        self.assertEqual(fm.split("---\r\nname: a\r\n---\r\nbody\r\n")[0], {"name": "a"})
        self.assertEqual(fm.headings("## One\n```\n## not a heading\n```\n## Two\n"), ["One", "Two"])

    def test_strict_errors(self):
        for text, message in (
            ("name: a\n---\n", "line 1"),
            ("---\nname: a\n", "no closing"),
            ("---\n---\n", "empty"),
            ("---\nname: a\nname: b\n---\n", "duplicate key 'name'"),
            ("---\n  name: a\n---\n", "invalid key"),
            ("---\nName: a\n---\n", "invalid key"),
            ("---\nname:\n---\n", "non-empty value"),
            ("---\nname:a\n---\n", "one space"),
            ("---\n- a\n---\n", "expected 'key: value'"),
            ("---\n\nname: a\n---\n", "expected 'key: value'"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(fm.FrontMatterError) as caught:
                    fm.split(text)
                self.assertIn(message, str(caught.exception))

    def test_render_round_trip_and_checks(self):
        fields = {"name": "a", "summary": "one line"}
        self.assertEqual(fm.parse(fm.render(fields) + "body\n"), fields)
        with self.assertRaises(fm.FrontMatterError):
            fm.render({"name": "two\nlines"})
        self.assertEqual(fm.check_keys({"a": "1", "c": "3"}, ("a", "b"), ("d",)),
                         ["missing key 'b'", "unknown key 'c'"])
        self.assertEqual(fm.token_estimate(""), 0)
        self.assertEqual(fm.token_estimate("abcde"), 2)


if __name__ == "__main__":
    unittest.main()
