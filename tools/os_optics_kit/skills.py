"""Show and install the kit's one vendor-neutral agent skill, optical-design; build and check its index (skills.json).

Usage:
  os-optics-kit skills show                         print the entry, skills/optical-design/SKILL.md: read it first
  os-optics-kit skills show NAME [PAGE]             print reference NAME (tools/NAME.md, ...) or one of its pages
  os-optics-kit skills show PATH                    print a page by its path in the skill (commands.md, tools/x.md)
  os-optics-kit skills list                         the index (compact JSON): the entry, references and files
  os-optics-kit skills install --dest DIR [--only a,b] [--force] [--dry-run]
                                                    install the skill as DIR/optical-design/ with its index
                                                    index.json (DIR: the agent host's skills directory)
  os-optics-kit skills index --check [--root DIR]   validate the skill; compare skills.json and the install history
  os-optics-kit skills index --write [--root DIR]   validate, then (re)generate skills.json and the install history

The kit is one skill: the folder skills/optical-design/ holds the only SKILL.md (the bilingual entry), entry-root
pages such as commands.md (and contributed.md, contributed-2.md, ... for contributed commands, linked from
commands.md), and reference pages in areas: tools/NAME.md (kind tool), contrib/NAME.md (kind contribution),
workflows/NAME.md (kind workflow) and guides/NAME.md (kind guide), each with optional subpages AREA/NAME/PAGE.md.
Page and folder names are kebab-case ([a-z0-9] words joined by '-'); hidden files are ignored. A reference page has
flat front matter (name = file stem, description, version, command, requires, optional kind) and the sections When to
use, When not to use, Inputs, Outputs, Minimal example, Limits, Version, in this order; the entry has name and
description (EN and ZH triggers, at most 1024 characters) and optional license and compatibility. Every page:
ceil(characters / 4) <= 900 tokens, UTF-8, LF, no agent host named. Links are backticked paths relative to the skill
folder (`commands.md`, `tools/sweep.md`); every page is reachable from SKILL.md (link a new page from commands.md or
another page that SKILL.md reaches). Every CLI tool command has tools/COMMAND.md.

install writes the entry, every entry-root page and the selected references. Without --only it installs every
reference. --only writes only the named references: references already installed (listed in DIR/optical-design/
index.json) stay listed in the new index.json and their files are not read, changed or reported, even with --force.
Upgrading a kit <= 0.6.0 install with --only also writes the references being migrated from it. Nothing is written
at DIR's top level, and DIR may not lie inside an installed skill folder. A planned file with the same content is
unchanged; one that differs is replaced when the kit wrote it (its LF-normalised SHA-256 is recorded in the installed
index.json or in the kit's install history), otherwise the whole install is refused unless --force. Files of
DIR/optical-design that the kit no longer ships are removed when kit-owned and kept otherwise. Symbolic links and
junctions inside DIR/optical-design are never followed: one on the way to a planned file refuses the install. A kit
<= 0.6.0 install (DIR/NAME/SKILL.md per skill plus DIR/skills.json, schema_version 1) is cleaned up per directory:
removed when every file in it is kit-owned, else left whole with a LEGACY_SKILL_KEPT warning; its skills.json is
removed once none of the directories it lists remains, else kept with a LEGACY_INDEX_KEPT warning. Symbolic links
are never followed or deleted and directories holding no kit file are not touched. --dry-run reports the plan
(status PLANNED, with the same refusals) and writes nothing.

Exit codes: 0 done / index current, 1 index or history stale or the skill invalid, 4 usage error or refused install.
"""

from __future__ import annotations

import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from . import _frontmatter as fm
from . import _output
from ._engine import ENGINE_DISTRIBUTION, ENGINE_REQUIREMENT
from ._resources import data_root
from ._version import __version__

PROG = "os-optics-kit skills"
SCHEMA = "os-optics-kit.skills"
SCHEMA_VERSION = 2
INDEX_FILE = "skills.json"
INSTALL_INDEX = "index.json"
SKILL_FILE = "SKILL.md"
#: the kit's one skill: skills/ENTRY_NAME/SKILL.md, installed as DIR/ENTRY_NAME/
ENTRY_NAME = "optical-design"
ENTRY_DIR = f"skills/{ENTRY_NAME}"
#: kind of a reference page -> the area folder of the entry holding it
AREAS = {"tool": "tools", "contribution": "contrib", "workflow": "workflows", "guide": "guides"}
AREA_KINDS = {folder: kind for kind, folder in AREAS.items()}
KINDS = tuple(AREAS)
TEMPLATE = "templates/reference.md"
ENTRY_REQUIRED_KEYS = ("name", "description")
ENTRY_OPTIONAL_KEYS = ("license", "compatibility")
REQUIRED_KEYS = ("name", "description", "version", "command", "requires")
OPTIONAL_KEYS = ("kind",)
SECTIONS = ("When to use", "When not to use", "Inputs", "Outputs", "Minimal example", "Limits", "Version")
MAX_NAME = 40
MAX_DESCRIPTION = 300
MAX_ENTRY_DESCRIPTION = 1024
PAGE_BUDGET = fm.BUDGETS[SKILL_FILE]
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
#: the file name of every page but the entry (kebab-case .md)
PAGE_FILE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md")
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
#: a backticked page path; it is a link (resolved in the skill folder) when it has no "/" or starts with an area
LINK = re.compile(r"`([a-z0-9-]+(?:/[a-z0-9-]+)*\.md)`")
CJK = re.compile(r"[㐀-鿿]")
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")
DISTRIBUTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
#: names of agent hosts and host-specific protocols that a vendor-neutral skill does not mention
HOST_TERMS = ("MCP", "Claude", "Anthropic", "OpenAI", "ChatGPT", "Codex", "Copilot", "Gemini", "Cursor")
NON_TOOL_COMMANDS = ("cases", "skills", "contrib")
#: the install history: every kit-shipped version (LF-normalised SHA-256) of each skill file, legacy and entry
HISTORY_FILE = "skill_history.json"
HISTORY_SCHEMA = "os-optics-kit.skill-history"
HISTORY_SCHEMA_VERSION = 1
PACKAGED_HISTORY = Path(__file__).resolve().with_name(HISTORY_FILE)
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 4


class SkillsError(Exception):
    """A refused request with a stable ``code`` (printed as a JSON error, exit 4)."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self):
        return {"code": self.code, "message": str(self), **self.details}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SkillsError("BAD_ARGUMENT", f"{self.prog}: {message}")


# --------------------------------------------------------------------------------------------- checking pages

def tool_commands():
    """The CLI tool commands (every one needs a reference page tools/<command>.md)."""
    from .cli import COMMANDS

    return [name for name in COMMANDS if name not in NON_TOOL_COMMANDS]


def _kind(fields):
    if "kind" in fields:
        return fields["kind"]
    command = fields.get("command", "")
    if command == "none":
        return "guide"
    return "contribution" if command.startswith("os-optics-kit contrib") else "tool"


def _check_text(label, data):
    """``(text, problems)`` of any page of the skill: UTF-8 (text None otherwise), LF, budget, vendor-neutral."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, [f"{label} is not UTF-8 ({exc.reason})"]
    problems = []
    if b"\r" in data:
        problems.append(f"{label} must use LF line endings")
    tokens = fm.token_estimate(text)
    if tokens > PAGE_BUDGET:
        problems.append(f"{label} is {tokens} tokens ({fm.TOKEN_ESTIMATE}), budget {PAGE_BUDGET}")
    for term in HOST_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", text):
            problems.append(f"{label} names the agent host or protocol {term!r}; the skill is vendor-neutral")
    return text, problems


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _raise_if_unreadable(path, kind=None):
    """``workflow_common.raise_if_unreadable``: a closed skill folder is refused as ``READ_DENIED`` (``main``), not
    reported missing (Python 3.14's ``Path.is_file`` answers False for it)."""
    from . import workflow_common as wc

    wc.raise_if_unreadable(path, kind)


def check_entry(path):
    """``(skill, problems)`` of the entry ``.../optical-design/SKILL.md``: its index record (None when unreadable)."""
    path = Path(path)
    label = SKILL_FILE
    _raise_if_unreadable(path, kind="file")
    if not path.is_file():
        return None, [f"no {ENTRY_DIR}/{SKILL_FILE}: the skill's entry is missing"]
    data = path.read_bytes()
    text, problems = _check_text(label, data)
    if text is None:
        return None, problems
    try:
        fields, _body = fm.split(text)
    except fm.FrontMatterError as exc:
        return None, problems + [f"{label}: front matter: {exc}"]
    problems += [f"{label}: {p}" for p in fm.check_keys(fields, ENTRY_REQUIRED_KEYS, ENTRY_OPTIONAL_KEYS)]
    name = fields.get("name")
    if name is not None and (name != ENTRY_NAME or path.parent.name != ENTRY_NAME):
        problems.append(f"{label}: name {name!r} and its folder must both be {ENTRY_NAME!r}")
    description = fields.get("description")
    if description is not None:
        if len(description) > MAX_ENTRY_DESCRIPTION:
            problems.append(f"{label}: description is {len(description)} characters, at most {MAX_ENTRY_DESCRIPTION}")
        if not (CJK.search(description) and LATIN_WORD.search(description)):
            problems.append(f"{label}: description must carry English and Chinese triggers")
    skill = {"name": fields.get("name", ENTRY_NAME), "description": fields.get("description", ""), "dir": ENTRY_DIR,
             "path": SKILL_FILE, "tokens": fm.token_estimate(text), "sha256": _sha256(data)}
    return skill, problems


def check_reference(path, area_kind=None):
    """``(reference, problems)`` of one reference page ``<area>/<name>.md`` of the skill folder.

    ``reference`` is its index record (None when unreadable); ``pages`` lists the subpages ``<area>/<name>/*.md``
    found next to it (regular files; hidden files and links are not pages). ``area_kind`` is the kind the page's
    area requires (``tool``, ``contribution``, ``workflow`` or ``guide``); by default the kind of the page's parent
    folder (``tools`` -> ``tool``, ...), none when that folder is not an area. Contribution tooling uses this to check a single new page."""
    path = Path(path)
    name, area = path.stem, path.parent.name
    if area_kind is None:
        area_kind = AREA_KINDS.get(area)
    folder = AREAS.get(area_kind, area) if area_kind else area
    label = f"{folder}/{path.name}"
    _raise_if_unreadable(path, kind="file")
    if not path.is_file():
        return None, [f"{label}: no such page"]
    data = path.read_bytes()
    text, problems = _check_text(label, data)
    if text is None:
        return None, problems
    try:
        fields, body = fm.split(text)
    except fm.FrontMatterError as exc:
        return None, problems + [f"{label}: front matter: {exc}"]
    problems += [f"{label}: {p}" for p in fm.check_keys(fields, REQUIRED_KEYS, OPTIONAL_KEYS)]
    problems += [f"{label}: {p}" for p in fm.check_sections(body, SECTIONS)]
    problems += [f"{label}: {p}" for p in _check_fields(name, fields)]
    kind = _kind(fields)
    if area_kind is not None and kind in KINDS and kind != area_kind:
        problems.append(f"{label}: kind {kind!r} (stated or inferred from its command) must be {area_kind!r}, "
                        f"the kind of {folder}/; a {kind} page lives in {AREAS[kind]}/")
    if area_kind in ("tool", "contribution") and fields.get("command") == "none":
        problems.append(f"{label}: command 'none' is only for pages in {AREAS['workflow']}/ and {AREAS['guide']}/")
    subpages = path.parent / name
    pages = sorted(f"{folder}/{name}/{page.name}" for page in subpages.glob("*.md")
                   if not page.name.startswith(".") and not _is_link(page) and page.is_file()
                   ) if subpages.is_dir() and not _is_link(subpages) else []
    reference = {"name": fields.get("name", name), "kind": kind, "description": fields.get("description", ""),
                 "version": fields.get("version", ""), "command": fields.get("command", ""),
                 "requires": fields.get("requires", ""), "path": f"{folder}/{path.name}", "pages": pages,
                 "tokens": fm.token_estimate(text), "sha256": _sha256(data)}
    return reference, problems


def _check_fields(stem, fields):
    from .cli import COMMANDS

    problems = []
    name = fields.get("name")
    if name is not None:
        if name != stem:
            problems.append(f"name {name!r} differs from the file name {stem}.md")
        if not NAME.fullmatch(name) or len(name) > MAX_NAME:
            problems.append(f"name {name!r} must be kebab-case, at most {MAX_NAME} characters")
        if name == ENTRY_NAME:
            problems.append(f"name {name!r} is the skill's own name; a reference needs another")
    description = fields.get("description")
    if description is not None and len(description) > MAX_DESCRIPTION:
        problems.append(f"description is {len(description)} characters, at most {MAX_DESCRIPTION}")
    version = fields.get("version")
    if version is not None and not SEMVER.fullmatch(version):
        problems.append(f"version {version!r} is not MAJOR.MINOR.PATCH")
    kind = fields.get("kind")
    if kind is not None and kind not in KINDS:
        problems.append(f"kind {kind!r} must be one of {', '.join(KINDS)}")
    command = fields.get("command")
    if command is not None and command != "none":
        words = command.split()
        if len(words) < 2 or words[0] != "os-optics-kit" or words[1] not in COMMANDS:
            problems.append(f"command {command!r} must be 'none' or 'os-optics-kit <command> ...' with a command "
                            f"of the CLI ({', '.join(COMMANDS)})")
    requires = fields.get("requires")
    if requires is not None and requires != "none":
        for item in (part.strip() for part in requires.split(";")):
            if not item:
                problems.append("requires has an empty item (items are separated by '; ')")
                continue
            distribution = DISTRIBUTION.match(item)
            if distribution and distribution.group(0).lower() == ENGINE_DISTRIBUTION:
                if item != f"{ENGINE_DISTRIBUTION}{ENGINE_REQUIREMENT}":
                    problems.append(f"requires {item!r}: the engine requirement of this kit is "
                                    f"{ENGINE_DISTRIBUTION}{ENGINE_REQUIREMENT}")
    return problems


def _is_link(path):
    """True for a symbolic link or a Windows junction (neither is ever followed)."""
    if os.path.islink(path):
        return True
    is_junction = getattr(Path, "is_junction", None)  # Python 3.12+
    return bool(is_junction is not None and is_junction(Path(path)))


def _walk(directory):
    """``(files, links)``: relative POSIX paths of the regular files and of the symbolic links and junctions (files
    or folders) under ``directory``, recursively, without following any link."""
    files, links = [], []
    pending = [Path(directory)]
    base = Path(directory)
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for item in entries:
                relative = (Path(item.path).relative_to(base)).as_posix()
                if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                    links.append(relative)
                elif item.is_dir(follow_symlinks=False):
                    pending.append(Path(item.path))
                else:
                    files.append(relative)
    return sorted(files), sorted(links)


def _skill_files(directory):
    """Relative POSIX paths of every file named SKILL.md under ``directory`` (recursive, links not followed)."""
    _raise_if_unreadable(directory, kind="dir")
    if not Path(directory).is_dir():
        return []
    files, links = _walk(directory)
    return [p for p in files + links if p.rsplit("/", 1)[-1] == SKILL_FILE]


def _is_link_token(token):
    return "/" not in token or token.split("/", 1)[0] in AREA_KINDS


def collect(root):
    """``(catalog, problems)`` of the skill under ``root/skills/optical-design``.

    ``catalog`` holds ``skill`` (the entry's record, None when unreadable), ``references`` (sorted by name) and
    ``files`` (every file of the skill folder with its SHA-256 and tokens, sorted by path). The kit-level checks:
    exactly one SKILL.md under ``root/skills`` and none under ``root/templates``; only .md pages, in the documented
    layout with kebab-case names; names unique across areas; every backticked link resolves; every page is reachable
    from SKILL.md; every CLI tool command has ``tools/<command>.md`` with command ``os-optics-kit <command>``; the contributor template
    ``root/templates/reference.md`` (when present) is well formed."""
    root = Path(root)
    skills_dir = root / "skills"
    entry_dir = skills_dir / ENTRY_NAME
    catalog: dict = {"skill": None, "references": [], "files": []}
    if not entry_dir.is_dir() or entry_dir.is_symlink():
        return catalog, [f"no skill folder {ENTRY_DIR}/"]
    problems = []
    for item in sorted(skills_dir.iterdir()):
        if item.name != ENTRY_NAME and not item.name.startswith((".", "_")):
            problems.append(f"skills/{item.name}: only {ENTRY_DIR}/ belongs in skills/; a domain guide is "
                            f"{ENTRY_DIR}/guides/<name>.md, linked from commands.md")
    for found in _skill_files(skills_dir):
        if found != f"{ENTRY_NAME}/{SKILL_FILE}":
            problems.append(f"skills/{found}: a second {SKILL_FILE}; the kit ships exactly one, "
                            f"{ENTRY_DIR}/{SKILL_FILE} (other pages are <area>/<name>.md)")
    problems += [f"templates/{found}: the templates hold no {SKILL_FILE} (the reference page template is "
                 f"{TEMPLATE})" for found in _skill_files(root / "templates")]

    paths, links = (
        [p for p in found if not any(part.startswith(".") for part in p.split("/"))] for found in _walk(entry_dir))
    problems += [f"{p}: a symbolic link; the skill folder holds regular files only" for p in links]
    if SKILL_FILE not in paths:
        problems.append(f"no {ENTRY_DIR}/{SKILL_FILE}: the skill's entry is missing")
    data = {p: (entry_dir / p).read_bytes() for p in paths}
    texts: dict[str, str] = {}
    references = []
    for path in paths:
        parts = path.split("/")
        if not path.endswith(".md"):
            problems.append(f"{path}: only Markdown pages (.md) belong in the skill folder")
            continue
        if path != SKILL_FILE and not (all(NAME.fullmatch(part) for part in parts[:-1])
                                       and PAGE_FILE.fullmatch(parts[-1])):
            problems.append(f"{path}: page and folder names are kebab-case ([a-z0-9] words joined by '-', pages end "
                            "in .md), so that a backticked link can reach the page; rename it")
            continue
        if path == SKILL_FILE:
            skill, found = check_entry(entry_dir / path)
            catalog["skill"] = skill
            problems += found
        elif len(parts) == 1:
            problems += _check_text(path, data[path])[1]
        elif parts[0] not in AREA_KINDS:
            problems.append(f"{path}: {parts[0]}/ is not an area; pages live in "
                            f"{', '.join(f'{folder}/' for folder in AREA_KINDS)}")
        elif len(parts) == 2:
            reference, found = check_reference(entry_dir / path)
            problems += found
            if reference is not None:
                references.append(reference)
        elif len(parts) == 3:
            if f"{parts[0]}/{parts[1]}.md" not in data:
                problems.append(f"{path}: subpage without a reference page {parts[0]}/{parts[1]}.md")
            problems += _check_text(path, data[path])[1]
        else:
            problems.append(f"{path}: too deep; pages are <area>/<name>.md and <area>/<name>/<page>.md")
        try:
            texts[path] = data[path].decode("utf-8")
        except UnicodeDecodeError:
            pass

    by_name: dict[str, dict] = {}
    by_path = {reference["path"]: reference for reference in references}
    for reference in references:
        other = by_name.setdefault(reference["name"], reference)
        if other is not reference:
            problems.append(f"{reference['path']}: name {reference['name']!r} is also {other['path']}; names are "
                            "unique across areas")
    problems += _check_links(texts)
    for command in tool_commands():
        reference = by_path.get(f"{AREAS['tool']}/{command}.md")
        if reference is None:
            problems.append(f"CLI tool command {command!r} has no reference page {AREAS['tool']}/{command}.md")
        elif reference["command"] != f"os-optics-kit {command}":
            problems.append(f"{reference['path']}: command must be 'os-optics-kit {command}', got "
                            f"{reference['command']!r}")
    template = root / TEMPLATE
    if template.is_file():
        problems += [f"{TEMPLATE}: {p}" for p in check_template(template.read_text(encoding="utf-8"))]
    catalog["references"] = sorted(references, key=lambda r: (r["name"], r["path"]))
    catalog["files"] = [{"path": p, "sha256": _sha256(data[p]), "tokens": fm.token_estimate(texts.get(p, ""))}
                        for p in paths]
    return catalog, problems


def _check_links(texts):
    """Broken links and pages that SKILL.md does not reach (breadth-first over the links)."""
    problems, edges = [], {}
    for path, text in texts.items():
        if not path.endswith(".md"):
            continue
        targets = []
        for token in dict.fromkeys(LINK.findall(text)):
            if not _is_link_token(token):
                continue
            if token in texts:
                targets.append(token)
            else:
                problems.append(f"{path} refers to {token}, which is not in {ENTRY_DIR}/ (links are relative to "
                                "the skill folder)")
        edges[path] = targets
    if SKILL_FILE in edges:
        reached, queue = {SKILL_FILE}, deque([SKILL_FILE])
        while queue:
            for target in edges.get(queue.popleft(), ()):
                if target not in reached:
                    reached.add(target)
                    queue.append(target)
        problems += [f"{path} is not reachable from {SKILL_FILE}: link it as `{path}` from commands.md (or another "
                     f"page reached from {SKILL_FILE})" for path in sorted(edges) if path not in reached]
    return problems


def check_template(text):
    """Problems of the contributor template: parseable front matter with the reference keys and sections."""
    try:
        fields, body = fm.split(text)
    except fm.FrontMatterError as exc:
        return [f"front matter: {exc}"]
    return fm.check_keys(fields, REQUIRED_KEYS, OPTIONAL_KEYS) + fm.check_sections(body, SECTIONS)


# --------------------------------------------------------------------------------------------- index

def build_index(catalog, *, directory=ENTRY_DIR, installed_by=None):
    """The skills.json document of ``catalog`` (see ``collect``); ``directory`` is the skill folder that every
    ``path`` is relative to (``"."`` in an installed index.json, which also states ``installed_by``)."""
    index = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "kit_version": __version__}
    if installed_by:
        index["installed_by"] = installed_by
    index.update({"token_estimate": fm.TOKEN_ESTIMATE, "budgets": dict(fm.BUDGETS),
                  "skill": dict(catalog["skill"] or {}, dir=directory),
                  "references": [dict(reference) for reference in catalog["references"]],
                  "files": [dict(item) for item in catalog["files"]]})
    return index


def index_text(index):
    """The checked-in text of an index: 2-space indented JSON, keys in schema order, LF, final newline."""
    return json.dumps(index, indent=2, ensure_ascii=False) + "\n"


def load_index(root=None):
    path = Path(root or data_root()) / INDEX_FILE
    _raise_if_unreadable(path, kind="file")  # a closed root is READ_DENIED, not a missing index
    if not path.is_file():
        raise SkillsError("INDEX_MISSING", f"{path.as_posix()} not found; generate it with "
                          "'os-optics-kit skills index --write'")
    index = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(index, dict) or index.get("schema") != SCHEMA or index.get("schema_version") != SCHEMA_VERSION:
        raise SkillsError("INDEX_STALE", f"{path.as_posix()} is not a {SCHEMA} index of schema_version "
                          f"{SCHEMA_VERSION}; regenerate it with 'os-optics-kit skills index --write'")
    return index


def reference_names(index):
    return [reference["name"] for reference in index["references"]]


# --------------------------------------------------------------------------------------------- install history

def lf_sha256(data):
    """SHA-256 of ``data`` with CRLF line endings normalised to LF (a Windows checkout's copy hashes the same)."""
    return _sha256(bytes(data).replace(b"\r\n", b"\n"))


def empty_history():
    return {"schema": HISTORY_SCHEMA, "schema_version": HISTORY_SCHEMA_VERSION, "legacy": {}, "entry": {}}


def load_history(path=None):
    """The install history (default: the packaged ``os_optics_kit/skill_history.json``); empty when missing."""
    path = Path(path or PACKAGED_HISTORY)
    if not path.is_file():
        return empty_history()
    history = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(history, dict) or history.get("schema") != HISTORY_SCHEMA
            or not isinstance(history.get("legacy"), dict) or not isinstance(history.get("entry"), dict)):
        raise SkillsError("HISTORY_INVALID", f"{path.as_posix()} is not a {HISTORY_SCHEMA} document")
    return history


def merge_history(history, *, legacy=None, entry=None):
    """A new history: the union of ``history`` and the ``{path: sha256 or [sha256, ...]}`` maps (never drops)."""
    merged = empty_history()
    for part, extra in (("legacy", legacy), ("entry", entry)):
        table: dict[str, set] = {key: set(values) for key, values in (history or {}).get(part, {}).items()}
        for key, values in (extra or {}).items():
            table.setdefault(key, set()).update([values] if isinstance(values, str) else values)
        merged[part] = {key: sorted(table[key]) for key in sorted(table)}
    return merged


def history_text(history):
    """The checked-in text of the history: 2-space JSON, sorted keys and hashes, LF, final newline."""
    return json.dumps(merge_history(history), indent=2, ensure_ascii=False) + "\n"


def history_path(root):
    """The history file a kit checkout at ``root`` maintains (``tools/os_optics_kit/skill_history.json``), or None
    when ``root`` is not a checkout (packaged data, a bare skills tree)."""
    package = Path(root) / "tools" / "os_optics_kit"
    return package / HISTORY_FILE if package.is_dir() else None


def legacy_names(history):
    """The skill directory names of the kit <= 0.6.0 layout recorded in the history."""
    return sorted({key.split("/", 1)[0] for key in history.get("legacy", {})} - {ENTRY_NAME})


# --------------------------------------------------------------------------------------------- commands

def cmd_list(args):
    index = load_index(args.root)
    _output.emit(index)
    return EXIT_OK


def resolve_page(index, name=None, page=None):
    """The path (relative to the skill folder) that ``skills show [NAME [PAGE]]`` prints; raises SkillsError."""
    files = [item["path"] for item in index["files"]]
    references = {reference["name"]: reference for reference in index["references"]}
    if name is None or name == ENTRY_NAME:
        path = SKILL_FILE if page is None else page
        if path not in files:
            raise SkillsError("PAGE_UNKNOWN", f"the {ENTRY_NAME} skill has no page {path!r}", known=files)
        return path
    if "/" in name or name.endswith(".md"):
        if page is not None:
            raise SkillsError("BAD_ARGUMENT", f"{PROG} show: a page path ({name!r}) takes no PAGE")
        if name not in files:
            raise SkillsError("PAGE_UNKNOWN", f"the {ENTRY_NAME} skill has no page {name!r}", known=files)
        return name
    reference = references.get(name)
    if reference is None:
        raise SkillsError("SKILL_UNKNOWN", f"no skill or reference {name!r}", known=[ENTRY_NAME, *references])
    if page is None or page in (SKILL_FILE, reference["path"], reference["path"].rsplit("/", 1)[-1]):
        return reference["path"]  # SKILL.md: the reference page itself (the kit <= 0.6.0 form)
    pages = {path.rsplit("/", 1)[-1]: path for path in reference["pages"]}
    if page in reference["pages"]:
        return page
    if page in pages:
        return pages[page]
    raise SkillsError("PAGE_UNKNOWN", f"reference {name!r} has no page {page!r}", known=list(pages))


def cmd_show(args):
    root = Path(args.root or data_root())
    index = load_index(root)
    path = resolve_page(index, args.name, args.page)
    _output.write((root / index["skill"]["dir"] / path).read_text(encoding="utf-8"))
    return EXIT_OK


def cmd_index(args):
    root = Path(args.root or data_root())
    catalog, problems = collect(root)
    summary = {"skill": ENTRY_NAME, "references": len(catalog["references"])}
    if problems:
        _output.emit({"status": "INVALID", **summary, "problems": problems})
        return EXIT_FAILED
    text = index_text(build_index(catalog))
    path = root / INDEX_FILE
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    stored = history_path(root)
    history_current = history_new = None
    if stored is not None:
        history_current = stored.read_text(encoding="utf-8") if stored.is_file() else None
        old = load_history(stored) if history_current is not None else empty_history()
        history_new = history_text(merge_history(old, entry={item["path"]: item["sha256"]
                                                             for item in catalog["files"]}))
    summary.update(path=path.as_posix(), history=stored.as_posix() if stored is not None else None)
    if args.check:
        stale = []
        if current != text:
            stale.append(f"{INDEX_FILE} is {'missing' if current is None else 'out of date'}")
        if history_new is not None and history_current != history_new:
            state = "missing" if history_current is None else "missing hashes of the current pages"
            stale.append(f"{HISTORY_FILE} is {state}")
        if stale:
            _output.emit({"status": "STALE", **summary,
                    "problems": [f"{p}; run 'os-optics-kit skills index --write'" for p in stale]})
            return EXIT_FAILED
        _output.emit({"status": "CURRENT", **summary})
        return EXIT_OK
    written = []
    for target, old_text, new_text in ((path, current, text), (stored, history_current, history_new)):
        if target is not None and new_text is not None and old_text != new_text:
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(new_text)
            written.append(target.as_posix())
    _output.emit({"status": "WRITTEN" if written else "UNCHANGED", **summary, "written": written})
    return EXIT_OK


# --------------------------------------------------------------------------------------------- install

def _kit_index(path):
    """The parsed kit index at ``path`` (a regular file), or None when it is not one."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return document if isinstance(document, dict) and document.get("schema") == SCHEMA else None


def _legacy_index(path):
    """The parsed skills.json of a kit <= 0.6.0 install at ``path``: schema os-optics-kit.skills, schema_version 1
    (or none) and a ``skills`` list; None for anything else (a current index, a foreign file, a link)."""
    if _is_link(path) or not path.is_file():
        return None
    document = _kit_index(path)
    if document is None or not isinstance(document.get("skills"), list):
        return None
    version = document.get("schema_version", 1)
    return document if type(version) is int and version == 1 else None


def _recorded_hashes(document):
    recorded: dict[str, set] = {}
    for item in (document or {}).get("files", []) if isinstance(document, dict) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str):
            recorded.setdefault(item["path"], set()).add(item["sha256"])
    return recorded


def _installed_references(document):
    """``{name: record}`` of the well-formed reference records of an installed index.json (paths in the layout)."""
    found = {}
    for record in (document or {}).get("references", []) if isinstance(document, dict) else []:
        if not isinstance(record, dict):
            continue
        name, path, pages = record.get("name"), record.get("path"), record.get("pages", [])
        if not (isinstance(name, str) and isinstance(path, str) and isinstance(pages, list)):
            continue
        parts = path.split("/")
        if len(parts) != 2 or parts[0] not in AREA_KINDS or parts[1] != f"{name}.md" or not PAGE_FILE.fullmatch(
                parts[1]):
            continue
        folder = f"{path[:-3]}/"
        if all(isinstance(page, str) and page.startswith(folder) and PAGE_FILE.fullmatch(page[len(folder):])
               for page in pages):
            found.setdefault(name, record)
    return found


def _is_skill_folder(path):
    return path.name == ENTRY_NAME and (path / INSTALL_INDEX).is_file() and _kit_index(path / INSTALL_INDEX) is not None


def _unsafe_folder(entry_dir, relative):
    """The first existing folder on the way from ``entry_dir`` to the file ``relative`` (entry_dir included) that is
    a symbolic link, a junction or not a directory; None when every existing one is a real directory."""
    current = Path(entry_dir)
    for part in ["", *relative.split("/")[:-1]]:
        current = current / part if part else current
        if not os.path.lexists(current):
            return None
        if _is_link(current) or not current.is_dir():
            return current
    return None


def _prune_empty(directory, stop):
    """Remove ``directory`` and its parents up to (not including) ``stop`` while they are empty."""
    directory, stop = Path(directory), Path(stop)
    while directory != stop and stop in directory.parents:
        try:
            directory.rmdir()
        except OSError:
            return
        directory = directory.parent


def _legacy_step(dest, history):
    """The kit <= 0.6.0 install in ``dest`` (read only): ``(removed, kept, folders, warnings, index_document)``."""
    legacy_removed, legacy_kept, legacy_files, warnings = [], [], [], []
    legacy_document = _legacy_index(dest / INDEX_FILE)
    listed = [item.get("name") for item in (legacy_document or {}).get("skills", []) if isinstance(item, dict)]
    table = history.get("legacy", {})
    for name in legacy_names(history):
        folder = dest / name
        if _is_link(folder) or not folder.is_dir():
            continue
        files, links = _walk(folder)
        owned = [f for f in files if lf_sha256((folder / f).read_bytes()) in table.get(f"{name}/{f}", ())]
        if not owned and name not in listed:
            continue  # a foreign skill that shares a legacy name (no kit file, not in the old kit index)
        foreign = [f"{name}/{f}" for f in sorted(set(files) - set(owned)) + links]
        if foreign:
            legacy_kept.append({"name": name, "paths": foreign})
            warnings.append({"code": "LEGACY_SKILL_KEPT", "name": name, "paths": foreign,
                             "message": f"{name}/ from an earlier kit install holds files the kit did not write; it "
                                        "was left whole: move your changes, then delete it"})
        else:
            legacy_removed.append(name)
            legacy_files.append(folder)
    if legacy_document is not None:
        remaining = [name for name in listed if isinstance(name, str) and name not in legacy_removed
                     and NAME.fullmatch(name) and (dest / name).is_dir()]
        if remaining:
            legacy_kept.append({"name": INDEX_FILE, "paths": [INDEX_FILE], "remaining": remaining})
            warnings.append({"code": "LEGACY_INDEX_KEPT", "name": INDEX_FILE, "paths": [INDEX_FILE],
                             "message": f"{INDEX_FILE} of an earlier kit install still lists directories that "
                                        f"remain ({', '.join(remaining)}); it was kept"})
        else:
            legacy_removed.append(INDEX_FILE)
    migrating = [name for name in listed if isinstance(name, str)]
    migrating += [item["name"] for item in legacy_kept if item["name"] != INDEX_FILE]
    migrating += [name for name in legacy_removed if name != INDEX_FILE]
    return legacy_removed, legacy_kept, legacy_files, warnings, list(dict.fromkeys(migrating))


def install(dest, *, only=None, force=False, root=None, dry_run=False, history=None):
    """Install the skill into ``dest`` as ``dest/optical-design/`` (see the module docstring); returns the summary
    document. ``history`` replaces the packaged install history (a dict as in ``load_history``)."""
    root = Path(root or data_root())
    dest = Path(dest)
    index = load_index(root)
    history = load_history() if history is None else history
    references = {reference["name"]: reference for reference in index["references"]}
    requested = list(dict.fromkeys(only or []))
    unknown = [name for name in requested if name not in references]
    if unknown:
        raise SkillsError("SKILL_UNKNOWN", f"unknown reference(s): {', '.join(unknown)}", known=list(references))
    if dest.exists() and not dest.is_dir():
        raise SkillsError("DEST_NOT_A_DIRECTORY", f"{dest.as_posix()} exists and is not a directory")
    absolute, real = Path(os.path.abspath(dest)), Path(os.path.realpath(dest))
    for folder in dict.fromkeys([absolute, *absolute.parents, real, *real.parents]):
        if _is_skill_folder(folder):
            raise SkillsError("DEST_IS_SKILL_FOLDER", f"{dest.as_posix()} is or lies inside the installed {ENTRY_NAME} "
                              f"skill {folder.as_posix()}; --dest is the skills directory that holds it (its parent)")
    entry_dir = dest / ENTRY_NAME
    prefix = f"{ENTRY_NAME}/"
    if _is_link(entry_dir) or (os.path.lexists(entry_dir) and not entry_dir.is_dir()):
        raise SkillsError("DEST_PATH_NOT_A_DIRECTORY", f"{entry_dir.as_posix()} exists and is not a directory (or is "
                          "a link); nothing was written")
    index_path = entry_dir / INSTALL_INDEX
    if _is_link(index_path) or (index_path.exists() and not index_path.is_file()):
        raise SkillsError("DEST_PATH_NOT_A_FILE", f"{index_path.as_posix()} exists and is not a file; nothing was "
                          "written")
    existing = _kit_index(index_path) if index_path.is_file() else None
    recorded = _recorded_hashes(existing)
    legacy_removed, legacy_kept, legacy_files, warnings, migrating = _legacy_step(dest, history)

    # the references to write; with --only, the ones installed before stay listed but are never read or written
    carried: dict[str, dict] = {}
    if not only:
        to_write = list(references)
    else:
        chosen = set(requested)
        if existing is None:  # upgrading a kit <= 0.6.0 install: keep what it had
            chosen |= {name for name in migrating if name in references}
        to_write = [name for name in references if name in chosen]
        carried = {name: record for name, record in _installed_references(existing).items() if name not in chosen}

    def kit_owned(relative, content):
        digest = lf_sha256(content)
        return digest in recorded.get(relative, ()) or digest in history.get("entry", {}).get(relative, ())

    source = root / index["skill"]["dir"]
    planned = [item["path"] for item in index["files"] if "/" not in item["path"]]
    for name in to_write:
        planned += [references[name]["path"], *references[name]["pages"]]
    planned = sorted(dict.fromkeys(planned))
    # files the stale walk leaves alone: those of carried references and, with --only, of unselected references
    untouched = [(record["path"], [record["path"], *record["pages"]]) for record in carried.values()]
    if only:
        untouched += [(references[name]["path"], [references[name]["path"], *references[name]["pages"]])
                      for name in references if name not in to_write]
    untouched_paths = {path for _page, paths in untouched for path in paths} - set(planned)
    untouched_folders = tuple(f"{page[:-3]}/" for page, _paths in untouched)

    def left_alone(relative):
        return relative in untouched_paths or f"{relative}/".startswith(untouched_folders)  # a file, a folder link

    for relative in [INSTALL_INDEX, *planned]:
        unsafe = _unsafe_folder(entry_dir, relative)
        if unsafe is not None:
            raise SkillsError("DEST_PATH_NOT_A_DIRECTORY", f"{unsafe.as_posix()} is a symbolic link, a junction or not "
                              f"a directory, on the way to {(entry_dir / relative).as_posix()}; links are never "
                              "followed; nothing was written")
    plan, written, upgraded, unchanged, conflicts = [], [], [], [], []
    for relative in planned:
        target = entry_dir / relative
        content = (source / relative).read_bytes()
        label = prefix + relative
        if os.path.islink(target):
            conflicts.append(label)
        elif _is_link(target) or (target.exists() and not target.is_file()):
            raise SkillsError("DEST_PATH_NOT_A_FILE", f"{target.as_posix()} exists and is not a file; nothing was "
                              "written")
        elif target.is_file():
            present = target.read_bytes()
            if present == content:
                unchanged.append(label)
                continue
            (upgraded if kit_owned(relative, present) else conflicts).append(label)
        else:
            written.append(label)
        plan.append((target, content, label))

    carried_paths = {path for record in carried.values() for path in [record["path"], *record["pages"]]}
    carried_files = {item["path"]: item for item in (existing or {}).get("files", [])
                     if isinstance(item, dict) and item.get("path") in carried_paths - set(planned)}
    catalog = {"skill": index["skill"],
               "references": sorted([references[name] for name in to_write] + list(carried.values()),
                                    key=lambda r: (r["name"], r["path"])),
               "files": sorted([item for item in index["files"] if item["path"] in planned]
                               + list(carried_files.values()), key=lambda item: item["path"])}
    index_bytes = index_text(build_index(catalog, directory=".", installed_by=f"os-optics-kit {__version__}")
                             ).encode("utf-8")
    index_label = prefix + INSTALL_INDEX
    if index_path.is_file():
        if existing is None:
            conflicts.append(index_label)
        elif index_path.read_bytes() == index_bytes:
            unchanged.append(index_label)
        else:
            upgraded.append(index_label)
    else:
        written.append(index_label)
    if conflicts and not force:
        raise SkillsError("DEST_FILE_DIFFERS", "existing files differ from the kit's and the kit did not write them; "
                          "nothing was written (use --force to overwrite them)", dest=dest.as_posix(),
                          paths=conflicts)

    removed, kept = [], []
    if entry_dir.is_dir():
        files, links = _walk(entry_dir)
        for relative in files:
            if relative in planned or relative == INSTALL_INDEX or left_alone(relative):
                continue
            owned = kit_owned(relative, (entry_dir / relative).read_bytes())
            (removed if owned else kept).append(prefix + relative)
        kept += [prefix + relative for relative in links if relative not in planned and not left_alone(relative)]

    overwritten = conflicts if force else []
    changed = written or upgraded or overwritten or removed or legacy_removed
    document = {"status": "PLANNED" if dry_run else "INSTALLED" if changed else "UNCHANGED",
                "dest": dest.as_posix(), "skill": ENTRY_NAME, "entry": prefix + SKILL_FILE, "references": to_write,
                "written": written, "upgraded": upgraded, "unchanged": unchanged, "overwritten": overwritten,
                "removed": removed, "kept": kept, "legacy_removed": legacy_removed, "legacy_kept": legacy_kept,
                "warnings": warnings}
    if dry_run:
        return document

    for target, content, label in plan:
        if label in unchanged:
            continue
        if os.path.islink(target):
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    if index_label not in unchanged:
        entry_dir.mkdir(parents=True, exist_ok=True)
        index_path.write_bytes(index_bytes)
    for label in removed:
        target = dest / label
        target.unlink()
        _prune_empty(target.parent, entry_dir)
    for folder in legacy_files:
        for relative in _walk(folder)[0]:
            (folder / relative).unlink()
        for current, _dirs, _files in os.walk(folder, topdown=False):
            try:
                os.rmdir(current)
            except OSError:
                pass
    if INDEX_FILE in legacy_removed:
        (dest / INDEX_FILE).unlink()
    return document


def cmd_install(args):
    only = [name.strip() for name in args.only.split(",") if name.strip()] if args.only else None
    _output.emit(install(args.dest, only=only, force=args.force, root=args.root, dry_run=args.dry_run))
    return EXIT_OK


def build_parser():
    parser = _Parser(prog=PROG, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", metavar="{list,show,install,index}")
    sub.required = True
    root_help = "Kit directory holding skills/ and skills.json (default: the installed package data or checkout)"
    p = sub.add_parser("list", help="Print the index of the skill (compact JSON)")
    p.add_argument("--root", type=Path, help=root_help)
    p.set_defaults(handler=cmd_list)
    p = sub.add_parser("show", help="Print the entry SKILL.md, a reference or one of its pages")
    p.add_argument("name", nargs="?", help=f"a reference name (sweep), {ENTRY_NAME} (the entry) or a page path in "
                                           "the skill (commands.md, workflows/run-case.md); default: the entry")
    p.add_argument("page", nargs="?", help="a page of the reference, e.g. compensation.md")
    p.add_argument("--root", type=Path, help=root_help)
    p.set_defaults(handler=cmd_show)
    p = sub.add_parser("install", help=f"Install the skill as DIR/{ENTRY_NAME}/")
    p.add_argument("--dest", type=Path, required=True,
                   help="The agent host's skills directory (created when missing)")
    p.add_argument("--only", help="Comma-separated reference names to write; references installed earlier stay "
                                  "listed and untouched (default: write every reference)")
    p.add_argument("--force", action="store_true", help="Overwrite existing files that differ and the kit did not "
                                                        "write")
    p.add_argument("--dry-run", action="store_true", help="Report the plan (status PLANNED); write nothing")
    p.add_argument("--root", type=Path, help=root_help)
    p.set_defaults(handler=cmd_install)
    p = sub.add_parser("index", help="Check or write skills.json and the install history")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true",
                      help="Validate the skill; fail when skills.json or the install history is stale")
    mode.add_argument("--write", action="store_true",
                      help="Validate the skill and write skills.json and the install history")
    p.add_argument("--root", type=Path, help=root_help)
    p.set_defaults(handler=cmd_index)
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = build_parser().parse_args(argv)
        return args.handler(args)
    except SystemExit as exc:  # --help
        return exc.code if isinstance(exc.code, int) else EXIT_OK if exc.code is None else EXIT_USAGE
    except (SkillsError, OSError, ValueError) as exc:
        from . import workflow_common as wc

        denied = wc.denied_output(exc) if isinstance(exc, OSError) else None
        error = (denied or exc).as_dict() if denied or isinstance(exc, SkillsError) \
            else {"code": type(exc).__name__, "message": str(exc)}
        _output.print_json({"error": error}, sys.stderr, separators=None)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
