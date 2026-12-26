"""``os-optics-kit contrib tool``: package a helper script as a kit command with its reference page and tests.

HELPER.py must define ``main(argv) -> int`` (argparse ``--help`` included). It becomes
``tools/os_optics_kit/MODULE.py`` and ``os-optics-kit COMMAND``, with the reference page
``skills/optical-design/tools/NAME.md`` (from templates/reference.md and its ``--help``), a line for it in
``skills/optical-design/contributed.md`` (linked from commands.md, so the skill's entry reaches it; a full page
links a next one, contributed-2.md, ...) and ``tests/test_MODULE.py`` (import, registration, ``--help`` with and
without the engine, doctests). The kit stays one skill: the page is a reference under the optical-design entry,
never a second SKILL.md. The tests and ``skills index --write`` (skills.json and the install history) run in a
temporary clone of your kit checkout before the patch is written. The bundle mirrors the repository paths under
BUNDLE/tool/; edit its reference page, route line and tests, then ``--refresh BUNDLE`` re-runs the checks and
rebuilds the patch (on the checkout's current route pages, keeping your line). ``--open-pr`` opens the pull request
with your own ``gh`` login; ``--dry-run`` stays on this device.

Exit codes: 0 bundle ready (or PR opened), 1 a check or the generated tests failed, 4 usage error or refusal (JSON
with status ERROR on stdout).
"""

from __future__ import annotations

import argparse
import ast
import re
import shutil
import sys
import textwrap
from pathlib import Path

from .. import _tempdir
from .. import _frontmatter as fm
from .._engine import ENGINE_REQUIREMENT
from .. import skills as kit_skills
from . import _common as C
from . import _templates as T

REQUIRED_KEYS = kit_skills.REQUIRED_KEYS
REQUIRED_SECTIONS = list(kit_skills.SECTIONS)
RESERVED_MODULES = {"cli", "contrib", "skills", "cases", "_resources", "_version", "_engine", "_frontmatter",
                    "__init__", "__main__"}
KINDS = set(kit_skills.KINDS)
#: the contributor template of a reference page (templates/reference.md)
TEMPLATE = Path(kit_skills.TEMPLATE).name
ENTRY_DIR = kit_skills.ENTRY_DIR
TOOLS_AREA = kit_skills.AREAS["tool"]
#: the entry-root page that lists every command; its last section links the contributed-commands pages
COMMANDS_FILE = "commands.md"
COMMANDS_PAGE = f"{ENTRY_DIR}/{COMMANDS_FILE}"
CONTRIBUTED_HEADING = "## Contributed commands"
#: the entry-root pages that hold one route line per contributed tool: contributed.md, then contributed-2.md, ...
#: (each page links the next from its last line, so the chain is reachable from SKILL.md through commands.md)
CONTRIBUTED_FILE = "contributed.md"
CONTRIBUTED_HEADER = ("# optical-design: contributed commands\n\nCommands added with `contrib tool`, one line each: "
                      "page — command — use. Read the page before its command.\n")
#: the note of a contributed-commands page without lines (the shipped contributed.md); the first line replaces it
CONTRIBUTED_EMPTY = "No contributed commands yet."
#: the commands.md line that links the first contributed-commands page
CONTRIBUTED_LINK = f"Commands added with `contrib tool`: `{CONTRIBUTED_FILE}`."
NEXT_PAGE = "More contributed commands: `{page}`."
HISTORY = f"tools/os_optics_kit/{kit_skills.HISTORY_FILE}"


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise C.ContribError("BAD_ARGUMENT", message, hint="os-optics-kit contrib tool --help")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="os-optics-kit contrib tool", description=__doc__,
                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("helper", nargs="?", help="the helper script (defines main(argv) -> int)")
    parser.add_argument("--name", help="reference name, kebab-case (skills/optical-design/tools/NAME.md); also the "
                                       "command unless --command")
    parser.add_argument("--command", help="os-optics-kit subcommand (default: NAME)")
    parser.add_argument("--module", help="module name under os_optics_kit (default: from the file name)")
    parser.add_argument("--description", help="what it does and when to use it, at most 300 characters "
                                              "(default: the helper's docstring)")
    parser.add_argument("--repo", help="os-optics-kit Git checkout to patch (default: the checkout around the "
                                       "current directory; without one, the installed package is used and no "
                                       "patch is written)")
    parser.add_argument("--base", help="commit of the checkout the patch applies to (default: HEAD)")
    parser.add_argument("--out", help="bundle directory (default: ./contrib-tool-NAME)")
    parser.add_argument("--refresh", metavar="BUNDLE", help="re-test an edited bundle and rebuild its patch")
    parser.add_argument("--dry-run", action="store_true", help="stay on this device: no PR")
    parser.add_argument("--open-pr", action="store_true", help="fork, push and open the PR with your own gh login")
    parser.add_argument("--force", action="store_true", help="regenerate an existing bundle from scratch")
    parser.add_argument("--upstream", default=C.UPSTREAM, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        result = contribute_tool(args)
    except C.ContribError as exc:
        C.emit(exc.as_dict())
        return exc.exit_code
    except PermissionError as exc:  # an input this process may not read: READ_DENIED, not a traceback
        refused = C.read_denied(exc)
        if refused is None:
            raise
        C.emit(refused.as_dict())
        return refused.exit_code
    C.emit(result)
    return C.EXIT_OK


# ------------------------------------------------------------------------------------------------- the helper

def analyze_helper(source: str, kit_modules: set[str]) -> dict:
    """Static facts of a helper: docstring, ``main`` signature, imports. Raises ``HELPER_INVALID``."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise C.ContribError("HELPER_INVALID", f"the helper does not parse: {exc}") from None
    problems = []
    mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
    if not mains:
        problems.append("no top-level 'def main(argv)': the kit calls main(argv) and uses its return value as the "
                        "exit code")
    else:
        arguments = mains[-1].args
        if not (arguments.posonlyargs or arguments.args or arguments.vararg):
            problems.append("main() takes no argument: define main(argv=None) and parse argv")
    absolute, relative, engine = set(), set(), False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                absolute.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                if node.module:
                    relative.add(node.module.split(".")[0])
                else:
                    relative.update(alias.name for alias in node.names)
            elif node.module:
                absolute.add(node.module.split(".")[0])
    engine = "os_optics" in absolute
    missing = sorted(relative - kit_modules)
    if missing:
        problems.append(f"relative imports of modules the kit does not have: {', '.join(missing)}")
    if absolute & {"cases", "examples"}:
        problems.append("tools never import cases: move the shared part into the helper")
    if problems:
        raise C.ContribError("HELPER_INVALID", "the helper cannot become a kit command", problems=problems)
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    third_party = sorted(absolute - stdlib - {"os_optics", "os_optics_kit", "__future__"} - kit_modules)
    return {"docstring": ast.get_docstring(tree) or "", "engine": engine, "third_party": third_party}


def first_sentence(text: str) -> str:
    paragraph = re.split(r"\n\s*\n", text.strip(), maxsplit=1)[0] if text.strip() else ""
    paragraph = re.sub(r"\s+", " ", paragraph)
    match = re.match(r"(.+?[.!?])(\s|$)", paragraph)
    return (match.group(1) if match else paragraph).strip()


def when_to_use(docstring: str, description: str) -> str:
    """The docstring's second paragraph (doctest lines left out) when it has one, else the description."""
    paragraphs = [p for p in re.split(r"\n\s*\n", docstring.strip()) if p.strip()][1:]
    for paragraph in paragraphs:
        lines = [line for line in paragraph.splitlines() if not line.lstrip().startswith((">>>", "..."))]
        text = re.sub(r"\s+", " ", " ".join(lines)).strip()
        if text and not text.lower().startswith("usage"):
            return text
    return description


def command_summary(description: str) -> str:
    summary = first_sentence(description).rstrip(".")
    if summary[:1].isupper() and not summary[1:2].isupper():
        summary = summary[0].lower() + summary[1:]
    return summary if len(summary) <= 90 else summary[:87].rstrip() + "..."


def class_name(module: str) -> str:
    return "".join(part.capitalize() for part in module.split("_") if part) + "Tests"


def inputs_text(help_text: str) -> str:
    return f"```text\n{help_text.strip()}\n```"


def skill_values(name: str, command: str, description: str, facts: dict, requires: str, requirement: str,
                 kit_version: str) -> dict[str, str]:
    """Values of the ``{{key}}`` placeholders of templates/reference.md (``inputs`` is added from ``--help``)."""
    return {
        "name": name, "description": description, "kind": "tool",
        "command": f"os-optics-kit {command}", "requires": requires, "kit_version": kit_version,
        "when_to_use": f"- {when_to_use(facts['docstring'], description)}",
        "when_not_to_use": "- When an `os-optics` command answers the question directly (`os-optics --help`).",
        "outputs": "- What the options above state; exit code 0 on success.",
        "example": f"os-optics-kit {command} --help\npython -m os_optics_kit {command} --help",
        "limits": (f"- Needs os-optics ({requirement}), imported when the command runs; `--help` works without it."
                   if facts["engine"] else "- Python standard library and os-optics-kit only."),
    }


# -------------------------------------------------------------------------------------------------- checkout

def virtual_checkout(workdir: Path) -> C.Clone:
    """Without a kit checkout: a copy of the installed package, to register and test the helper (no patch), with the
    installed skill's route pages (commands.md and the contributed-commands pages, when there are any) for the new
    route line."""
    import os_optics_kit
    root = workdir / "kit"
    shutil.copytree(Path(os_optics_kit.__file__).resolve().parent, root / "tools" / "os_optics_kit",
                    ignore=shutil.ignore_patterns("__pycache__", "_data"))
    (root / "tests").mkdir()
    (root / ENTRY_DIR / TOOLS_AREA).mkdir(parents=True)
    try:
        from .._resources import data_root
        installed = read_route_pages(data_root() / ENTRY_DIR)
    except FileNotFoundError:
        installed = {}
    for page, text in installed.items():
        C.write_text(root / ENTRY_DIR / page, text)
    return C.Clone(path=root, base="", branch="", identity=("", ""))


def reference_path(name: str) -> str:
    """The repository path of tool ``name``'s reference page."""
    return f"{ENTRY_DIR}/{TOOLS_AREA}/{name}.md"


def existing_references(repo: Path | None, base: str | None) -> set[str]:
    """Reference names (file stems of ``<area>/<name>.md`` in any area) of the checkout at ``base``, else of the
    installed skill's index (empty when it cannot be read)."""
    if repo is not None and base:
        listed = C.run(["git", "-C", str(repo), "ls-tree", "-r", "--name-only", base, "--", ENTRY_DIR])
        names = set()
        for line in listed.stdout.decode("utf-8", "replace").splitlines():
            parts = line[len(ENTRY_DIR) + 1:].split("/")
            if len(parts) == 2 and parts[0] in kit_skills.AREA_KINDS and parts[1].endswith(".md"):
                names.add(parts[1][:-3])
        return names
    try:
        return set(kit_skills.reference_names(kit_skills.load_index()))
    except (kit_skills.SkillsError, OSError, ValueError, KeyError, TypeError):
        return set()


def route_line(name: str, command: str, summary: str) -> str:
    """The route line of a contributed tool, in the form of commands.md: page — command — use (wrapped at 120)."""
    line = f"- `{TOOLS_AREA}/{name}.md` — `{command}` — {summary.rstrip('.')}."
    return "\n".join(textwrap.wrap(line, width=118, subsequent_indent="  ", break_long_words=False,
                                   break_on_hyphens=False))


def contributed_page(number: int) -> str:
    """The entry-relative name of contributed-commands page ``number`` (1: contributed.md, 2: contributed-2.md)."""
    return CONTRIBUTED_FILE if number == 1 else f"contributed-{number}.md"


def read_route_pages(entry: Path) -> dict[str, str]:
    """Entry-relative name -> text of the route pages in the skill folder ``entry``: commands.md and the
    contributed-commands pages (contributed.md, contributed-2.md, ... while each exists)."""
    pages = {}
    if (entry / COMMANDS_FILE).is_file():
        pages[COMMANDS_FILE] = (entry / COMMANDS_FILE).read_text(encoding="utf-8")
    number = 1
    while (entry / contributed_page(number)).is_file():
        pages[contributed_page(number)] = (entry / contributed_page(number)).read_text(encoding="utf-8")
        number += 1
    return pages


def bundled_route_pages(entry: Path) -> dict[str, str]:
    """The route pages a bundle holds under ``entry`` (only the ones its contribution changed, so the chain may
    start at any page), in page order."""
    found = [p.name for p in entry.glob("*.md") if p.is_file() and is_route_page(p.name)] if entry.is_dir() else []
    return {page: (entry / page).read_text(encoding="utf-8") for page in sorted(found, key=_page_order)}


CONTRIBUTED_RE = re.compile(r"contributed(?:-([2-9]|[1-9][0-9]+))?\.md")


def is_route_page(page: str) -> bool:
    """commands.md or a contributed-commands page (contributed.md, contributed-N.md for N >= 2)."""
    return page == COMMANDS_FILE or CONTRIBUTED_RE.fullmatch(page) is not None


def _page_order(page: str) -> int:
    """Sort key of route pages: commands.md (0), then the contributed-commands chain in order (1, 2, ...)."""
    match = CONTRIBUTED_RE.fullmatch(page)
    return int(match.group(1) or 1) if match else 0


def _chain(pages: dict[str, str]) -> list[str]:
    chain: list[str] = []
    while contributed_page(len(chain) + 1) in pages:
        chain.append(contributed_page(len(chain) + 1))
    return chain


def _route_span(text: str, name: str) -> tuple[int, int] | None:
    """Line indexes ``(start, end)`` of the route line linking ``tools/NAME.md`` with its continuation lines."""
    token = f"`{TOOLS_AREA}/{name}.md`"
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if token in line:
            start = index
            while start > 0 and lines[start].startswith("  "):
                start -= 1
            end = index + 1
            while end < len(lines) and lines[end].startswith("  "):
                end += 1
            return start, end
    return None


def route_block(pages: dict[str, str], name: str) -> str | None:
    """The route line (with its continuation lines) that links ``tools/NAME.md`` on any of ``pages``, else None."""
    for text in pages.values():
        span = _route_span(text, name)
        if span is not None:
            return "\n".join(text.split("\n")[span[0]:span[1]])
    return None


def _append_line(text: str, block: str) -> str:
    """``text`` with ``block`` as the last item of its list (the empty-page note dropped)."""
    lines = [line for line in text.rstrip("\n").split("\n") if line.strip() != CONTRIBUTED_EMPTY]
    while lines and not lines[-1].strip():
        lines.pop()
    gap = [] if lines and lines[-1].startswith(("- ", "  ")) else [""]
    return "\n".join(lines + gap + block.split("\n")) + "\n"


def _append_paragraph(text: str, paragraph: str) -> str:
    return text.rstrip("\n") + "\n\n" + paragraph + "\n"


def link_contributed(text: str) -> str:
    """commands.md ``text`` whose "Contributed commands" section (created at the end when missing) links
    contributed.md; unchanged when the page already links it."""
    if f"`{CONTRIBUTED_FILE}`" in text:
        return text
    lines = text.rstrip("\n").split("\n")
    if CONTRIBUTED_HEADING not in lines:
        return "\n".join(lines + ["", CONTRIBUTED_HEADING, "", CONTRIBUTED_LINK]) + "\n"
    start = lines.index(CONTRIBUTED_HEADING)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    rest = lines[end:]
    while rest and not rest[0].strip():
        rest.pop(0)
    return "\n".join(lines[:end] + ["", CONTRIBUTED_LINK] + ([""] + rest if rest else [])) + "\n"


def add_route(pages: dict[str, str], name: str, line: str, *,
              budget: int = kit_skills.PAGE_BUDGET) -> dict[str, str]:
    """The route pages (entry-relative name -> new text) that change when tool ``name``'s ``line`` is added.

    ``pages`` are commands.md and the contributed-commands chain (``read_route_pages``). The line goes to the last
    page of the chain. When it would leave that page no room for the link to a next page within ``budget`` tokens
    (``ceil(characters/4)``, measured on the exact text), the last page instead links a new page
    ``contributed-N.md`` from its last line, and the line goes there under the same header. Without
    contributed.md, the chain starts and commands.md links it. Idempotent: when any of ``pages`` already links
    ``tools/NAME.md``, nothing changes (``{}``)."""
    if any(f"`{TOOLS_AREA}/{name}.md`" in text for text in pages.values()):
        return {}
    changed: dict[str, str] = {}
    chain = _chain(pages)
    if chain:
        last, text = chain[-1], pages[chain[-1]]
    else:
        last, text = CONTRIBUTED_FILE, CONTRIBUTED_HEADER
        chain = [last]
        if COMMANDS_FILE in pages and link_contributed(pages[COMMANDS_FILE]) != pages[COMMANDS_FILE]:
            changed[COMMANDS_FILE] = link_contributed(pages[COMMANDS_FILE])
    following = contributed_page(len(chain) + 1)
    link = NEXT_PAGE.format(page=following)
    appended = _append_line(text, line)
    if fm.token_estimate(_append_paragraph(appended, link)) <= budget:
        changed[last] = appended
    else:
        changed[last] = _append_paragraph(text, link)
        changed[following] = _append_line(CONTRIBUTED_HEADER, line)
    return changed


def place_route(pages: dict[str, str], name: str, line: str) -> dict[str, str]:
    """The route pages that change so that tool ``name``'s route reads ``line``: an existing line for
    ``tools/NAME.md`` (with its continuation lines) is replaced in place, else ``add_route``."""
    for page, text in pages.items():
        span = _route_span(text, name)
        if span is not None:
            lines = text.split("\n")
            updated = "\n".join(lines[:span[0]] + line.split("\n") + lines[span[1]:])
            return {} if updated == text else {page: updated}
    return add_route(pages, name, line)


def help_text(clone: C.Clone, command: str, *, without_engine: bool = False):
    block = "sys.modules['os_optics'] = None; " if without_engine else ""
    script = (f"import sys; {block}sys.argv = ['os-optics-kit {command}']; "
              f"from os_optics_kit.cli import main; raise SystemExit(main([{command!r}, '--help']))")
    return C.run([sys.executable, "-c", script], cwd=clone.path, env=clone.env())


def fit_help(text: str, render) -> str:
    """The full ``--help`` when the skill page stays within its budget, else its usage paragraph."""
    full = text.strip()
    if fm.token_estimate(render(full)) <= kit_skills.PAGE_BUDGET:
        return full
    return re.split(r"\n\s*\n", full, maxsplit=1)[0]


def validate_skill(path: Path, name: str, command: str, *, kind: str = "tool") -> list[str]:
    """Problems of the reference page at ``path`` for reference ``name`` of command ``os-optics-kit COMMAND``: the
    skill's own page check (``skills.check_reference``: front matter, sections, kind of the area, budget, LF, UTF-8,
    vendor-neutral), the expected file name and command, and no unfilled placeholder. Links and reachability are
    checked by ``skills index --write`` in the clone, against the clone's own CLI."""
    path = Path(path)
    label = f"{kit_skills.AREAS.get(kind, kind)}/{path.name}"
    expected = f"os-optics-kit {command}"
    _reference, found = kit_skills.check_reference(path, area_kind=kind)
    # the new command is registered in the clone's cli.py only, not in the CLI running this check
    new_command = f"{label}: command {expected!r} must be 'none' or "
    problems = [p for p in found if not p.startswith(new_command)]
    if path.stem != name:
        problems.append(f"{label}: the page of reference {name!r} is {name}.md")
    if not path.is_file():
        return problems
    text = path.read_bytes().decode("utf-8", "replace")
    try:
        front, _body = fm.split(text)
    except fm.FrontMatterError:
        return problems
    if front.get("command") and front["command"] != expected:
        problems.append(f"{label}: command is {front['command']!r}, expected {expected!r}")
    if C.PLACEHOLDER_RE.search(text):
        problems.append(f"{label}: unfilled {{{{...}}}} placeholder")
    return problems


def run_tests(clone: C.Clone, module: str) -> dict:
    result = C.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", f"test_{module}.py", "-v"],
                   cwd=clone.path, env=clone.env())
    output = (result.stderr or b"").decode("utf-8", "replace")
    ran = re.search(r"Ran (\d+) tests?", output)
    summary = {"exit_code": result.returncode, "ran": int(ran.group(1)) if ran else 0,
               "result": "OK" if result.returncode == 0 else "FAILED"}
    if result.returncode != 0 or not summary["ran"]:
        raise C.ContribError("TESTS_FAILED", f"tests/test_{module}.py did not pass", problems=[C._tail(result.stderr)],
                             exit_code=C.EXIT_VERIFICATION, details={"tests": summary})
    return summary


# ------------------------------------------------------------------------------------------------------- flow

def contribute_tool(args) -> dict:
    warnings: list[str] = []
    previous = None
    if args.refresh:
        out = Path(args.refresh).resolve()
        previous = C.load_bundle(out, "tool")
        if any(getattr(args, key) for key in ("helper", "name", "command", "module", "description", "out")):
            raise C.ContribError("USAGE", "--refresh takes its name, files and prose from the bundle",
                                 hint="edit BUNDLE/tool/... and run --refresh again")
        name, command, module = previous["name"], previous["command"], previous["module"]
        helper_path = out / "tool" / "tools" / "os_optics_kit" / f"{module}.py"
    else:
        if not args.helper or not args.name:
            raise C.ContribError("USAGE", "HELPER.py and --name are required (or --refresh BUNDLE)",
                                 hint="os-optics-kit contrib tool my_helper.py --name my-helper --dry-run")
        name = C.check_name(args.name, what="reference name")
        if name == kit_skills.ENTRY_NAME:
            raise C.ContribError("NAME_INVALID", f"{name!r} is the skill's own name; a reference needs another",
                                 hint="pass --name COMMAND")
        command = C.check_name(args.command or name, what="command")
        helper_path = Path(args.helper)
        module = args.module or helper_path.stem.lower().replace("-", "_")
        if not C.MODULE_RE.match(module) or module in RESERVED_MODULES:
            raise C.ContribError("MODULE_INVALID", f"module name {module!r} is not usable",
                                 hint="pass --module snake_case_name")
        out = Path(args.out or f"contrib-tool-{name}").resolve()
        C.check_bundle_target(out, "tool", name, force=args.force)
    C.refuse_unreadable(helper_path, kind="file")  # a closed helper is READ_DENIED, not a missing one
    if not helper_path.is_file() or helper_path.suffix != ".py":
        raise C.ContribError("HELPER_MISSING", f"{helper_path} is not a Python file")

    repo = C.resolve_repo(args.repo)
    base = C.resolve_base(repo, args.base or (previous or {}).get("base_commit")) if repo else None
    page_rel = reference_path(name)
    if repo is not None and base is not None:
        if C.run(["git", "-C", str(repo), "cat-file", "-e", f"{base}:{ENTRY_DIR}/{kit_skills.SKILL_FILE}"]).returncode:
            raise C.ContribError("REPO_OUTDATED", f"the checkout at {base[:12]} has no {ENTRY_DIR}/"
                                 f"{kit_skills.SKILL_FILE}: it predates the kit's single optical-design skill",
                                 hint="update the checkout (git pull) or pass --base with a newer commit")
        for rel in (f"tools/os_optics_kit/{module}.py", f"tests/test_{module}.py"):
            if C.run(["git", "-C", str(repo), "cat-file", "-e", f"{base}:{rel}"]).returncode == 0:
                raise C.ContribError("TOOL_EXISTS", f"{rel} already exists in the kit",
                                     hint="choose another --name / --module")
    if not args.refresh and name in existing_references(repo, base):
        raise C.ContribError("TOOL_EXISTS", f"the optical-design skill already has a reference named {name!r}",
                             hint="choose another --name (reference names are unique across tools/, workflows/, "
                                  "contrib/ and guides/)")
    if command in C.kit_commands(repo):
        raise C.ContribError("COMMAND_EXISTS", f"os-optics-kit already has a {command!r} command",
                             hint="choose another --command")
    if name != command:
        raise C.ContribError("NAME_DIFFERS_FROM_COMMAND", f"a tool's reference page is {TOOLS_AREA}/COMMAND.md: "
                             f"--name {name!r} differs from the command {command!r}",
                             hint="leave out --command, or pass the same value as --name")

    workdir = Path(_tempdir.mkdtemp(prefix="os-optics-kit-contrib-"))
    try:
        branch = f"contrib/tool-{name}"
        clone = C.make_clone(repo, base, branch, workdir) if repo and base else virtual_checkout(workdir)
        if repo is None:
            warnings.append("NO_KIT_CHECKOUT: tested against the installed package; the bundle holds the files only")
        package = clone.path / "tools" / "os_optics_kit"
        kit_modules = {p.stem for p in package.glob("*.py")} | {p.name for p in package.iterdir() if p.is_dir()}
        source = helper_path.read_text(encoding="utf-8")
        facts = analyze_helper(source, kit_modules)
        if facts["third_party"]:
            warnings.append("THIRD_PARTY_IMPORTS: " + ", ".join(facts["third_party"]) + " are not dependencies of "
                            "os-optics-kit (os-optics, plot extra: matplotlib); a helper that needs them belongs "
                            "with a case")
        baseline = C.read_baseline(repo) or {}
        requirement = (baseline.get("engine") or {}).get("requirement") or ENGINE_REQUIREMENT
        requires = f"os-optics{requirement}" if facts["engine"] else "none"

        bundled_page = out / "tool" / page_rel
        if args.refresh and not bundled_page.is_file():
            legacy_page = out / "tool" / "skills" / name / kit_skills.SKILL_FILE
            if not legacy_page.is_file():
                raise C.ContribError("BUNDLE_INVALID", f"{out} has no tool/{page_rel}")
            # a bundle of kit <= 0.6.0 kept the page as skills/NAME/SKILL.md: move it to the reference path
            bundled_page.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(legacy_page, bundled_page)
            warnings.append(f"BUNDLE_LAYOUT_MIGRATED: tool/skills/{name}/{kit_skills.SKILL_FILE} is now "
                            f"tool/{page_rel}")
        if args.refresh:
            skill_front, _ = fm.split(bundled_page.read_text("utf-8"))
            description = skill_front.get("description", "")
        else:
            description = re.sub(r"\s+", " ", args.description or first_sentence(facts["docstring"])).strip()
        if not description:
            raise C.ContribError("DESCRIPTION_MISSING", "no --description and the helper has no docstring")
        if len(description) > 300:
            raise C.ContribError("DESCRIPTION_TOO_LONG", f"the description has {len(description)} characters; at most 300")

        # register and check --help
        C.write_text(package / f"{module}.py", source)
        cli = package / "cli.py"
        summary = command_summary(description)
        C.write_text(cli, C.register_command(cli.read_text(encoding="utf-8"), command, module, summary))
        shown = help_text(clone, command)
        if shown.returncode != 0:
            raise C.ContribError("HELP_FAILED", f"os-optics-kit {command} --help exited with {shown.returncode}",
                                 problems=[C._tail(shown.stderr or shown.stdout)], exit_code=C.EXIT_VERIFICATION)
        if help_text(clone, command, without_engine=True).returncode != 0:
            raise C.ContribError("HELP_NEEDS_ENGINE", f"os-optics-kit {command} --help fails without os-optics",
                                 hint="import os_optics inside the functions that use it, not at module level",
                                 exit_code=C.EXIT_VERIFICATION)

        skill_path = clone.path / page_rel
        pages_rel = f"{ENTRY_DIR}/{TOOLS_AREA}/{name}"
        test_path = clone.path / "tests" / f"test_{module}.py"
        if args.refresh:
            C.write_text(skill_path, bundled_page.read_text(encoding="utf-8"))
            extra = out / "tool" / pages_rel  # the reference's own subpages, tools/NAME/PAGE.md
            for item in (sorted(extra.rglob("*")) if extra.is_dir() else []):
                if item.is_file():
                    target = clone.path / pages_rel / item.relative_to(extra)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(item, target)
            C.write_text(test_path, (out / "tool" / "tests" / f"test_{module}.py").read_text(encoding="utf-8"))
        else:
            values = skill_values(name, command, description, facts, requires, requirement,
                                  C.kit_version_of(clone.path))

            def render(help_text: str) -> str:
                return C.render_template(repo, TEMPLATE, {**values, "inputs": inputs_text(help_text)}, [])

            values["inputs"] = inputs_text(fit_help(shown.stdout.decode("utf-8", "replace"), render))
            C.write_text(skill_path, C.render_template(repo, TEMPLATE, values, warnings))
            C.write_text(test_path, T.TOOL_TEST_PY.format(command=command, module=module,
                                                          class_name=class_name(module)))
        # the route line: start from the clone's own route pages (never the bundle's copies, which may predate
        # the base); --refresh keeps the bundle's (possibly edited) line for this tool, in place or appended
        entry = clone.path / ENTRY_DIR
        route_pages = read_route_pages(entry)
        line = route_line(name, command, summary)
        bundled_line = route_block(bundled_route_pages(out / "tool" / ENTRY_DIR), name) if args.refresh else None
        routes: dict[str, str] = {}
        if COMMANDS_FILE not in route_pages and CONTRIBUTED_FILE not in route_pages:
            warnings.append(f"NO_COMMANDS_PAGE: no {COMMANDS_PAGE} to link the page from; link `{TOOLS_AREA}/"
                            f"{name}.md` from {ENTRY_DIR}/{CONTRIBUTED_FILE} in a kit checkout")
        elif bundled_line is not None:
            routes = place_route(route_pages, name, bundled_line)
        else:
            routes = add_route(route_pages, name, line)
        for route_page, text in routes.items():
            C.write_text(entry / route_page, text)
        routes_rel = [f"{ENTRY_DIR}/{route_page}" for route_page in sorted(routes, key=_page_order)]
        listed_in = next((f"{ENTRY_DIR}/{route_page}" for route_page, text in read_route_pages(entry).items()
                          if _route_span(text, name) is not None), None)

        problems = validate_skill(skill_path, name, command)
        if problems:
            raise C.ContribError("SKILL_INVALID", f"the reference page does not meet the format of "
                                 f"{kit_skills.TEMPLATE}", problems=problems,
                                 hint=f"edit BUNDLE/tool/{page_rel} and run --refresh")
        tests = run_tests(clone, module)

        if repo is not None:
            indexed = clone.kit("skills", "index", "--write")
            if indexed.returncode != 0:
                raise C.ContribError("SKILLS_INDEX_FAILED", "os-optics-kit skills index --write refused the skill "
                                     "with the new reference page",
                                     problems=[C._tail(indexed.stdout or indexed.stderr)],
                                     hint=f"edit BUNDLE/tool/{page_rel} (or its route line in tool/{ENTRY_DIR}/"
                                          f"{CONTRIBUTED_FILE}) and run --refresh")
            skills_index = "regenerated by os-optics-kit skills index --write"
        else:
            skills_index = "not regenerated: no kit checkout (run 'os-optics-kit skills index --write' in one)"

        staged = [f"tools/os_optics_kit/{module}.py", page_rel]
        staged += [pages_rel] if (clone.path / pages_rel).is_dir() else []
        staged += routes_rel
        staged += [f"tests/test_{module}.py"]
        patch, committed = None, []
        subject = f"feat(tools): add the {command} command"
        if repo is not None:
            patch_dir = workdir / "patch"
            patch_dir.mkdir()
            paths = staged + ["tools/os_optics_kit/cli.py"] + [rel for rel in ("skills.json", HISTORY)
                                                                 if (clone.path / rel).exists()]
            message = (f"{subject}\n\n{description}\n\nos-optics-kit {command} -> os_optics_kit.{module}.main; "
                       f"reference page {page_rel}, listed in {listed_in or 'no route page'}; "
                       f"tests: {tests['ran']} passed. "
                       f"Requires: {requires}.")
            patch = C.commit_and_format_patch(clone, paths, message, patch_dir)
            committed = C.committed_files(clone)

        files = []
        for rel in staged:
            path = clone.path / rel
            for item in ([path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())):
                files.append(item.relative_to(clone.path).as_posix())
        pr_body = T.PR_BODY_TOOL.format(
            command=command, module=module, description=description,
            files_list="\n".join(f"- `{f}`" for f in (committed or files + ["tools/os_optics_kit/cli.py"])),
            help_without_engine="exit 0", test_result=f"{tests['ran']} tests, {tests['result']}",
            skills_index=skills_index, requires=requires,
            checklist="\n".join(f"- {item}" for item in [
                "[x] `main(argv) -> int`, registered in `COMMANDS`",
                f"[x] reference page `{page_rel}`: front matter and sections complete, within 900 tokens, "
                f"listed in `{listed_in or COMMANDS_PAGE}`; no second `SKILL.md`",
                "[x] generated tests pass",
            ]),
            kit_version=C.kit_version_of(clone.path),
        )

        if args.refresh:
            C.clear_bundle_outputs(out, "tool")
        else:
            C.prepare_bundle_dir(out, "tool", name, force=args.force)
        for rel in files:
            target = out / "tool" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clone.path / rel, target)
        C.write_text(out / "PR_BODY.md", pr_body)
        bundle_patch = None
        if patch is not None:
            bundle_patch = out / patch.name
            shutil.copyfile(patch, bundle_patch)
        manifest = {
            "schema": C.BUNDLE_SCHEMA, "schema_version": 1, "kind": "tool", "name": name, "command": command,
            "module": module, "kit_version": C.kit_version_of(clone.path), "base_commit": base or None,
            "branch": branch, "patch": bundle_patch.name if bundle_patch else None,
            "pr": {"title": subject, "body": "PR_BODY.md", "upstream": args.upstream},
            "commands_entry": {command: [module, summary]},
            "requires": requires,
            "files": [{"path": rel, "sha256": C.sha256_file(clone.path / rel)} for rel in files],
            "verification": {"help": "exit 0", "help_without_engine": "exit 0", "tests": tests,
                             "skills_index": skills_index},
            "warnings": warnings,
        }
        pr_info = None
        if args.open_pr:
            plan = C.PullRequestPlan(branch=branch, title=subject, body_file=out / "PR_BODY.md", upstream=args.upstream)
            if args.dry_run:
                pr_info = {"opened": False, "reason": "DRY_RUN", "planned": plan.planned_commands()}
            elif repo is None:
                pr_info = {"opened": False, "reason": "NO_PATCH"}
            else:
                pr_info = C.open_pull_request(plan, clone)
            manifest["pr"]["result"] = pr_info
        C.write_text(out / "bundle.json", C.dump_json(manifest))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    opened = bool(pr_info and pr_info.get("opened"))
    if pr_info and opened:
        next_step = f"pull request opened: {pr_info.get('url')}; follow the review there"
    elif args.refresh:
        next_step = C.submission_hint(out, bundle_patch)
    else:
        next_step = (f"edit {(out / 'tool' / page_rel).as_posix()} (When not to use, Outputs, Minimal "
                     f"example) and add tests to tool/tests/test_{module}.py, then run "
                     f"'os-optics-kit contrib tool --refresh {out}'; " + C.submission_hint(out, bundle_patch))
    return {
        "status": "PR_OPENED" if opened else "READY",
        "kind": "tool", "name": name, "command": command, "module": module, "dry_run": bool(args.dry_run),
        "bundle": str(out), "patch": str(bundle_patch) if bundle_patch else None, "pr_body": str(out / "PR_BODY.md"),
        "files": committed or files,
        "requires": requires,
        "verification": manifest["verification"],
        "warnings": warnings,
        **({"pr": pr_info} if pr_info else {}),
        "next_step": next_step,
    }
