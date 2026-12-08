"""Structural difference of Project objects, shared by ``edit`` (the change record) and ``compare`` (input keys).

Dicts are opened key by key and lists element by element:

* a list of objects that all carry one unique string ``*_id`` member (``surface_id``, ``member_id``, ``port_id``,
  ...; the singular of the list's name first, e.g. ``surfaces`` -> ``surface_id``) is matched by that id; its
  elements are labelled ``surfaces[S2]``;
* every other list (numbers such as ``position_mm`` or ``aspheric_coefficients``, objects without an id) is matched
  by index and labelled ``position_mm[2]``;
* a list element present on one side only is one entry holding the whole element (``"change": "added"`` /
  ``"removed"``); an id-matched element whose place among the elements of both sides changed is one ``"moved"``
  entry with its index before and after (its members are compared as well).

Each entry of ``diff`` is ``{"path", "pointer", "before", "after"}`` (plus ``"change"`` for a whole list element):
``path`` is the label (``model.surfaces[S2].radius_mm``), ``pointer`` the RFC 6901 JSON pointer of the member
relative to the compared object, with list **indices** (``/model/surfaces/1/radius_mm``, the address
``set_optical_model_value`` takes): the index in ``after``, in ``before`` for a removed element. A dict member absent
on one side has ``None`` there. ``flatten`` gives the same labels for one document, for comparing many documents key
by key.
"""

from __future__ import annotations

import re
from typing import Any

#: The absent side of a member or element (``None`` is a JSON value).
MISSING: Any = object()
_SUFFIX = re.compile(r"(\[[^\]]*\])+$")


def escape(token: Any) -> str:
    """One RFC 6901 reference token."""
    return str(token).replace("~", "~0").replace("/", "~1")


def field_name(path: str) -> str:
    """The member name a label ends with, without list segments (``position_mm[2]`` -> ``position_mm``)."""
    return _SUFFIX.sub("", path.rpartition(".")[2])


def pointer_name(pointer: str) -> str | None:
    """The last member name of a pointer that is not a list index (``/surfaces/0/aspheric_coefficients/1`` ->
    ``aspheric_coefficients``)."""
    named = [t for t in pointer.split("/")[1:] if not t.isdigit()]
    return named[-1].replace("~1", "/").replace("~0", "~") if named else None


def id_key(name: str | None, items: list) -> str | None:
    """The member that identifies the elements of ``items`` (module docstring), or None to match by index."""
    if not items or not all(isinstance(item, dict) for item in items):
        return None
    common = set(items[0]).intersection(*items[1:])
    candidates = sorted(key for key in common if key.endswith("_id")
                        and all(isinstance(item[key], str) and item[key] for item in items)
                        and len({item[key] for item in items}) == len(items))
    if not candidates:
        return None
    preferred = f"{name[:-1]}_id" if name and name.endswith("s") else None
    return preferred if preferred in candidates else candidates[0]


def _joint_key(name, before, after):
    keys = {id_key(name, side) for side in (before, after) if side}
    if len(keys) == 1:
        return keys.pop()
    return None  # no element on either side, or the sides disagree: match by index


def leaf_array(value) -> bool:
    """A list holding no object at any depth (numbers, strings, nested lists of them): tabulated data."""
    return isinstance(value, list) and all(leaf_array(v) if isinstance(v, list) else not isinstance(v, dict)
                                           for v in value)


def diff(before, after, path: str = "", pointer: str = "") -> list[dict]:
    """Changed members of ``after`` against ``before`` (module docstring); ``MISSING`` for an absent object."""
    out: list[dict] = []
    _diff(before, after, path, pointer, None, out)
    return out


def _entry(out, path, pointer, before, after, change=None, **extra):
    item = {"path": path, "pointer": pointer,
            "before": None if before is MISSING else before, "after": None if after is MISSING else after}
    if change is not None:
        item["change"] = change
    item.update(extra)
    out.append(item)


def _opened(a, b, kind):
    """Both sides are ``kind`` (or absent) and one is not empty: compare them member by member."""
    present = [v for v in (a, b) if v is not MISSING]
    return bool(present) and all(isinstance(v, kind) for v in present) and any(present)


def _diff(a, b, path, pointer, name, out):
    if _opened(a, b, dict):
        left = a if isinstance(a, dict) else {}
        right = b if isinstance(b, dict) else {}
        for key in sorted(set(left) | set(right)):
            _diff(left.get(key, MISSING), right.get(key, MISSING), f"{path}.{key}" if path else str(key),
                  f"{pointer}/{escape(key)}", key, out)
        return
    if _opened(a, b, list):
        _list_diff(a if isinstance(a, list) else [], b if isinstance(b, list) else [], path, pointer, name, out)
        return
    if a is MISSING and b is MISSING or a == b and type(a) is type(b) or _same_number(a, b):
        return
    if (a is MISSING and b is None) or (a is None and b is MISSING):
        return  # shown as None on both sides: no change to report
    _entry(out, path, pointer, a, b)


def _same_number(a, b):
    numbers = (int, float)
    return (isinstance(a, numbers) and isinstance(b, numbers) and not isinstance(a, bool)
            and not isinstance(b, bool) and a == b)


def _list_diff(a, b, path, pointer, name, out):
    key = _joint_key(name, a, b)
    if key is None:
        for index in range(max(len(a), len(b))):
            label, here = f"{path}[{index}]", f"{pointer}/{index}"
            if index >= len(a):
                _entry(out, label, here, MISSING, b[index], "added")
            elif index >= len(b):
                _entry(out, label, here, a[index], MISSING, "removed")
            else:
                _diff(a[index], b[index], label, here, None, out)
        return
    old = {item[key]: index for index, item in enumerate(a)}
    new = {item[key]: index for index, item in enumerate(b)}
    order_a = [ident for ident in old if ident in new]
    order_b = [ident for ident in new if ident in old]
    for ident, index in new.items():
        label, here = f"{path}[{ident}]", f"{pointer}/{index}"
        if ident not in old:
            _entry(out, label, here, MISSING, b[index], "added")
            continue
        if order_a.index(ident) != order_b.index(ident):
            _entry(out, label, here, old[ident], index, "moved")
        _diff(a[old[ident]], b[index], label, here, None, out)
    for ident, index in old.items():
        if ident not in new:
            _entry(out, f"{path}[{ident}]", f"{pointer}/{index}", a[index], MISSING, "removed")


def flatten(value, prefix: str, out: dict, *, leaf=None, elements: dict | None = None, name: str | None = None,
            orders: dict | None = None):
    """``out[label] = leaf(value)`` for every leaf of ``value`` under ``prefix``, labelled as ``diff`` labels them.

    ``leaf(value)`` may return a replacement for a leaf array (a list holding no object), which is then kept whole
    instead of opened; ``elements`` receives ``{label: element}`` of every list element that is an object or a
    list, so a reader can report an element present in only some documents as one entry; ``orders`` receives
    ``{label: [id, ...]}`` of every list matched by id, its ids in order, so a reader can report a reorder (whose
    elements' labels are unchanged)."""
    if isinstance(value, dict) and value:
        for key in sorted(value):
            flatten(value[key], f"{prefix}.{key}", out, leaf=leaf, elements=elements, name=key, orders=orders)
        return out
    if isinstance(value, list) and value:
        reduced = leaf(value) if leaf is not None and leaf_array(value) else value
        if reduced is not value:
            out[prefix] = reduced
            return out
        key = id_key(name, value)
        if key is not None and orders is not None:
            orders[prefix] = [item[key] for item in value]
        for index, item in enumerate(value):
            label = f"{prefix}[{item[key] if key else index}]"
            if elements is not None and isinstance(item, (dict, list)):
                elements[label] = item
            flatten(item, label, out, leaf=leaf, elements=elements, orders=orders)
        return out
    out[prefix] = leaf(value) if leaf is not None else value
    return out
