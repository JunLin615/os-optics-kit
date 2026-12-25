"""What the commands print: JSON for people and programs, and the Kit's own pages (Chinese, ``µm``, ``°``).

``print_json`` is the one way a command prints a JSON document. Paths and names are readable text where the stream can
show them, and JSON escapes (``\\uXXXX``) where it cannot, so the document is the same either way and printing it never
fails:

* UTF-8, or a terminal whose code page holds the character: the character itself;
* a pipe or file in another encoding (a Chinese Windows: GBK; ``C`` locale: ASCII): the escape, because its reader is
  a program that may expect UTF-8, and ASCII reads the same in all of them;
* what is no printable text (control characters, line separators, bytes of a name that is not UTF-8): the escape.

Files a command writes do not pass through here: their bytes stay as they are.
"""

from __future__ import annotations

import codecs
import json
import re
import sys
from typing import Any, Callable, IO

#: In JSON text: an escaped character (a surrogate pair is one), any other escape, a character beyond ASCII.
_CHARACTER = re.compile(r"\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|\\.|[^\x00-\x7f]")


def _shows(stream: IO[str] | None) -> Callable[[str], bool]:
    """Whether ``stream`` (None: UTF-8) is to get a printable character as it is, not its escape."""
    encoding = "utf-8" if stream is None else getattr(stream, "encoding", None)
    if encoding is None:  # text kept in memory
        return lambda character: True
    try:
        name = codecs.lookup(encoding).name
    except LookupError:
        return lambda character: False
    if name.startswith("utf-8"):
        return lambda character: True
    if stream is None or not stream.isatty():
        return lambda character: False

    def encodes(character: str) -> bool:
        try:
            character.encode(name)
        except UnicodeError:
            return False
        return True

    return encodes


def readable(text: str, stream: IO[str] | None = None) -> str:
    """The JSON ``text`` with each character beyond ASCII as ``stream`` (None: UTF-8) can show it: itself or its escape.
    ASCII text, escapes of ASCII characters and the layout stay as they are."""
    if text.isascii() and "\\u" not in text:
        return text
    shows = _shows(stream)

    def character(match: re.Match[str]) -> str:
        token = match[0]
        if token[0] == "\\" and token[1] != "u":
            return token
        value = json.loads(f'"{token}"')
        if value.isascii():
            return token
        return value if value.isprintable() and shows(value) else json.dumps(value)[1:-1]

    return _CHARACTER.sub(character, text)


def print_json(document: Any, stream: IO[str] | None = None, *, separators: tuple[str, str] | None = (",", ":"),
               **options: Any) -> None:
    """Print ``document`` on ``stream`` (default: stdout) as one JSON document with readable text; ``separators`` and
    ``options`` are those of ``json.dumps``."""
    stream = sys.stdout if stream is None else stream
    print(readable(json.dumps(document, separators=separators, **options), stream), file=stream, flush=True)


def write(text: str) -> None:
    """``text`` as UTF-8, whatever codec the console or the locale gives stdout."""
    stream = getattr(sys.stdout, "buffer", None)
    if stream is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        stream.write(text.encode("utf-8"))
        stream.flush()


def emit(document: Any) -> None:
    """``document`` as one line of compact JSON, its text readable (UTF-8, whatever stdout's codec)."""
    write(readable(json.dumps(document, separators=(",", ":"))) + "\n")
