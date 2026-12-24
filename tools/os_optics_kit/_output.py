"""Text on stdout for commands that print the Kit's own pages and names (Chinese, ``µm``, ``°``)."""

from __future__ import annotations

import json
import sys
from typing import Any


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
    """``document`` as one line of compact JSON, its text readable (UTF-8, not escaped)."""
    write(json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n")
