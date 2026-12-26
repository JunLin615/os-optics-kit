"""Which lens a spec entry was written for: the optional ``part_id`` of an entry under ``parts``.

A lens spec (``cad.lens_spec``) and a requirements file (``dfx.requirements``) are keyed by element id. After an edit the
same id can name another lens, which would then silently get the first one's tolerances. An entry that states the
``part_id`` it was written for (``LensPart.part_id``, made from the nominal part) can be checked:

* ``mismatches`` names every entry whose element is now another part, and where the part is now;
* ``cad export`` and ``export manufacturing`` refuse such a file (``SPEC_PART_MISMATCH``), ``dfx check`` says it in its
  notices;
* ``os-optics-kit cad spec PROJECT [--from FILE] --out NEW.json`` (``write_spec``) writes the ids: a new spec with one entry
  per lens, or ``FILE`` with each entry at the lens it was written for. It never decides that old values fit a changed lens.
  The surfaces of an entry at its lens are renamed by their faces (``front``, ``back``): a layer added to or removed from a
  cemented lens numbers the model's surfaces otherwise, but leaves each face where it is.

An entry without a ``part_id`` is used by its element id alone, as before.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import workflow_common as wc

FIELD = "part_id"
PATTERN = re.compile(r"P-[0-9A-F]{10}")
RULE = "must be a part ID such as P-1A2B3C4D5E ('os-optics-kit cad spec' writes it)"
#: ``schema`` of the files whose ``parts`` are keyed by element id.
SPEC_SCHEMA = "os-optics-kit.lens-spec"
SCHEMAS = (SPEC_SCHEMA, "os-optics-kit.dfx-requirements")

#: What ``place`` did with an entry.
KEPT, MOVED, RECORDED, ADDED, CHECK, LEFT_OUT = "KEPT", "MOVED", "RECORDED", "ADDED", "CHECK", "LEFT_OUT"
#: ``cad spec``: every entry has its lens, or some need a decision (exit 2).
WRITTEN, INCOMPLETE = "SPEC_WRITTEN", "INCOMPLETE"


def valid(value: Any) -> bool:
    return isinstance(value, str) and PATTERN.fullmatch(value) is not None


# --------------------------------------------------------------------------------------------- the check

@dataclass(frozen=True)
class Mismatch:
    """The entry ``entry`` was written for the part ``part_id``; the element of that id is now ``current`` (``None``: no
    exportable part, or no element at all: ``exists``) and the part is now ``now`` (elements without a matching entry of their
    own; empty: none)."""

    entry: str
    part_id: str
    current: str | None
    now: tuple[str, ...] = ()
    exists: bool = True

    def concerns(self, selected: Collection[str]) -> bool:
        """Whether a selected element takes, or lacks, the values of this entry."""

        return not self.exists or self.entry in selected or any(e in selected for e in self.now)

    def text(self) -> str:
        there = (f"there is no {self.entry} now" if not self.exists else
                 f"{self.entry} is now {self.current or 'no exportable part'}")
        where = f"; {self.part_id} is now {' or '.join(self.now)}" if self.now else ""
        return f"parts.{self.entry} was written for part {self.part_id}, but {there}{where}"

    def as_dict(self) -> dict[str, Any]:
        return {"entry": self.entry, "part_id": self.part_id, "current_part_id": self.current, "now": list(self.now)}


def _settled(parts: Mapping[str, Mapping], current: Mapping[str, str | None]) -> set[str]:
    """The entries whose element is still the part they were written for."""

    return {key for key, entry in parts.items() if entry.get(FIELD) and current.get(key) == entry[FIELD]}


def mismatches(parts: Mapping[str, Mapping], current: Mapping[str, str | None]) -> list[Mismatch]:
    """The entries of ``parts`` that state a part ID other than their element's in ``current`` (element id -> part ID,
    ``None`` for an element that is no exportable part, which is not compared)."""

    settled = _settled(parts, current)
    found = []
    for key, entry in parts.items():
        stated = entry.get(FIELD)
        if not stated or key in settled:
            continue
        now = tuple(e for e, part_id in current.items() if part_id == stated and e not in settled)
        if now or current.get(key):
            found.append(Mismatch(key, stated, current.get(key), now, key in current))
    return found


def _next(found: list[Mismatch], name: str, project: Mapping[str, Any]) -> str:
    def word(text: str) -> str:
        return f'"{text}"' if " " in text else text

    steps = []
    if any(m.now for m in found):
        configuration = f" --configuration {word(project['configuration'])}" if project.get("configuration") else ""
        steps.append(f"run 'os-optics-kit cad spec {word(project.get('name') or 'PROJECT.json')}{configuration} --from {word(name)} --out "
                     "NEW.json' to put each entry at the lens it was written for")
    steps += [f"check the values of parts.{m.entry} for the changed lens, then set its {FIELD} to {m.current}"
              for m in found if not m.now]
    return "; ".join(steps)


def refuse(doc: Any, selection: Any, selected: Collection[str]) -> None:
    """Refuse (``SPEC_PART_MISMATCH``) a spec or requirements document that states another part for a ``selected`` element of
    the Project (``lens_source.Selection``), or whose part for one stands under another id."""

    found = [m for m in mismatches(doc.parts, selection.part_ids) if m.concerns(selected)]
    if found:
        step = _next(found, doc.name, selection.project)
        raise wc.WorkflowError("SPEC_PART_MISMATCH", f"{doc.name}: {'; '.join(m.text() for m in found[:5])}"
                               + (f" (and {len(found) - 5} more)" if len(found) > 5 else "") + f". Next: {step}",
                               file=doc.name, mismatches=[m.as_dict() for m in found], next=step)


def notices(doc: Any, selection: Any, selected: Collection[str]) -> list[str]:
    """The same as sentences for a report that uses each entry at its element id all the same. An entry whose element does
    not exist cannot be used, so it is refused."""

    found = [m for m in mismatches(doc.parts, selection.part_ids) if m.concerns(selected)]
    if any(not m.exists for m in found):
        refuse(doc, selection, selected)
    return [f"{doc.name}: {m.text()}. The rows of {m.entry} use the values of that entry all the same. Next: "
            f"{_next([m], doc.name, selection.project)}." for m in found]


# --------------------------------------------------------------------------------------------- cad spec

def _glass_number(element_id: str) -> int:
    """The place of a glass in its component: 2 for ``D1:G2``, 1 for a single lens."""

    match = re.search(r":G(\d+)$", element_id)
    return 1 if match is None else int(match[1])


#: The keys of an entry's ``surfaces`` that name no model surface: every surface, and the two faces (``cad.lens_spec``).
_NOT_SURFACE_IDS = ("*", "front", "back")


def place(parts: Mapping[str, dict], current: Mapping[str, str | None],
          faces: Mapping[str, Mapping[str, str]] | None = None) -> tuple[dict[str, dict], list[dict[str, Any]]]:
    """``parts`` with every entry at the element that is the part it was written for, and what became of each entry.

    An entry moves only when one element and one entry share the part ID. An entry whose part is gone or ambiguous stays at
    its id with its old part ID (``CHECK``), or is left out when that id is no element or belongs to another entry. A moved entry that
    names surfaces by their model IDs has a message when its glass is now at another place in its component, where they are
    numbered otherwise.

    ``faces`` (element id -> model surface ID -> ``front`` | ``back``): an entry that is at its lens (kept, recorded, or moved
    within the same place of its component) has its surfaces renamed by their faces, which no renumbering of the model's
    surfaces moves; ``renamed`` in its record says which."""

    faces = faces or {}

    def by_face(element: str, entry: dict) -> tuple[dict, dict[str, str]]:
        names = faces.get(element)
        surfaces = entry.get("surfaces")
        if not names or not isinstance(surfaces, dict):
            return entry, {}
        renamed = {key: names[key] for key in surfaces if key in names and key not in _NOT_SURFACE_IDS}
        if not renamed or any(names[key] in surfaces for key in renamed):  # a face stated twice is for its command to refuse
            return entry, {}
        return {**entry, "surfaces": {renamed.get(key, key): value for key, value in surfaces.items()}}, renamed

    settled = _settled(parts, current)
    away = {m.entry: m for m in mismatches(parts, current)}
    moves = {key: m.now[0] for key, m in away.items() if len(m.now) == 1
             and not any(other.part_id == m.part_id for name, other in away.items() if name != key)}
    taken = settled | set(moves.values())
    placed: dict[str, dict] = {}
    done: list[dict[str, Any]] = []

    def note(entry: str, action: str, element: str | None, message: str | None = None,
             renamed: dict[str, str] | None = None) -> None:
        record: dict[str, Any] = {"entry": entry, "action": action, "element": element,
                                  "part_id": None if element is None else current.get(element)}
        if renamed:
            record["renamed"] = renamed
        done.append(record if message is None else {**record, "message": message})

    for key, entry in parts.items():
        now = current.get(key)
        if key in settled:
            placed[key], renamed = by_face(key, entry)
            note(key, KEPT, key, renamed=renamed)
        elif key in moves:
            to = moves[key]
            named = [sid for sid in entry.get("surfaces") or () if sid not in _NOT_SURFACE_IDS]
            if named and _glass_number(key) != _glass_number(to):
                placed[to] = entry
                note(key, MOVED, to, f"The surfaces of {to} are not numbered as those of {key} were: check which surface the "
                     f"values of {', '.join(named)} are for, and state them under front or back")
            else:
                placed[to], renamed = by_face(to, entry)
                note(key, MOVED, to, renamed=renamed)
        elif key in taken or key not in current:
            why = (f"{key} is another lens now, which has its own entry" if key in taken else
                   f"{key} names no single lens element of the Project")
            note(key, LEFT_OUT, None, f"{why}; the values of this entry are only in the file it came from")
        elif key in away:
            placed[key] = entry
            m = away[key]
            note(key, CHECK, key, f"{m.text()}. " + (
                f"Several entries or lenses share {m.part_id}: move this entry by hand" if m.now else
                f"Check its values for the changed lens, then set its {FIELD} to {now}"))
        elif now is None or entry.get(FIELD):
            placed[key] = entry
            note(key, KEPT, key)
        else:
            placed[key], renamed = by_face(key, {FIELD: now, **{k: v for k, v in entry.items() if k != FIELD}})
            note(key, RECORDED, key, renamed=renamed)
    waiting = {m.part_id for key, m in away.items() if key not in moves}
    for element, part_id in current.items():
        if element not in placed and part_id is not None and part_id not in waiting:
            placed[element] = {FIELD: part_id}
            note(element, ADDED, element)
    order = list(current)
    return dict(sorted(placed.items(), key=lambda item: order.index(item[0]))), done


_NUMBER = re.compile(r'"\\u0000(-?[0-9][0-9.eE+-]*)"')


def _read(path: Path) -> dict:
    """A spec or requirements file as a JSON object, its decimals kept as written (``_text``); one that its own commands
    refuse is refused alike."""

    from ..dfx import requirements
    from . import lens_spec

    try:
        document = json.loads(path.read_bytes().decode("utf-8-sig"), parse_float=lambda text: f"\0{text}")
    except (OSError, ValueError) as exc:
        raise wc.WorkflowError("SPEC_UNREADABLE", f"cannot read {path.name} as UTF-8 JSON: {exc}", spec=path.name) from None
    if not isinstance(document, dict) or document.get("schema") not in SCHEMAS:
        raise wc.WorkflowError("SPEC_INVALID", f"{path.name}: schema must be {' or '.join(SCHEMAS)}", field="schema")
    if document["schema"] == SPEC_SCHEMA:
        lens_spec.load_spec(path)
    else:
        requirements.load_requirements(path)
    return document


def _text(document: dict) -> str:
    return _NUMBER.sub(r"\1", json.dumps(document, indent=2, ensure_ascii=False)) + "\n"


def write_spec(args: Any) -> dict[str, Any]:
    """``os-optics-kit cad spec`` (module docstring)."""

    from . import lens_source

    source, out = Path(args.project), Path(args.out)
    wc.refuse_directory(out)
    project = source / lens_source.RUN_PROJECT_FILE if source.is_dir() else source
    if any(path is not None and wc._same_file(path, out) for path in (project, args.source_file, args.catalog)):
        raise wc.WorkflowError("OUTPUT_IS_INPUT", f"{out.name} is an input; choose another --out", out=out.as_posix())
    if out.exists() and not args.overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{out.name} exists; choose another --out or use --overwrite",
                               out=out.as_posix())
    document: dict[str, Any] = ({"schema": SPEC_SCHEMA, "schema_version": 1} if args.source_file is None
                                else _read(Path(args.source_file)))
    selection = lens_source.read_selection(source, [], configuration=args.configuration, catalog=args.catalog,
                                           all_lenses=True)
    from .lens_spec import face_keys

    faces = {part.element_id: {sid: face for face, sid in face_keys(part).items()} for part in selection.parts}
    parts, done = place(document.get("parts", {}), selection.part_ids, faces)
    wc.write_text_atomic(out, _text({**document, "parts": parts}))
    open_entries = any("message" in record for record in done)
    return {"status": INCOMPLETE if open_entries else WRITTEN, "out": out.as_posix(), "schema": document["schema"],
            "parts": done}
