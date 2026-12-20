"""``tree.store.parse_timestamp`` reads the form ``timestamp`` writes directly (every commit parses the time of every
journal event, so it is on the path whose cost grows with the tree, plan item P4.6) and gives ``time.strptime``'s
answer for every text."""

from __future__ import annotations

import calendar
import random
import time

from os_optics_kit.tree import store as st


def _reference(text) -> float:
    try:
        return float(calendar.timegm(time.strptime(text, st.TIME_FORMAT)))
    except (TypeError, ValueError):
        return 0.0


EDGES = ["2026-12-18T22:43:07Z", "1970-01-01T00:00:00Z", "1969-12-31T23:59:59Z", "2024-02-29T23:59:59Z",
         "2023-02-29T00:00:00Z", "2026-04-31T00:00:00Z", "2026-12-31T23:59:60Z", "2026-12-31T23:59:61Z",
         "2026-12-31T23:59:62Z", "2026-13-01T00:00:00Z", "2026-00-10T00:00:00Z", "2026-12-00T00:00:00Z",
         "2026-04-30T24:00:00Z", "2026-12-18T22:60:07Z", "0000-01-01T00:00:00Z", "0001-01-01T00:00:00Z",
         "9999-12-31T23:59:59Z", "2026-1-2T3:4:5Z", " 2026-12-18T22:43:07Z", "2026-12-18T22:43:07Z ",
         "2026-12-18T22:43:07Z\n", "2026-12-18T22:43:07", "2026-12-18t22:43:07z", "2026-12-18 22:43:07Z",
         "\uff12\uff10\uff12\uff16-12-18T22:43:07Z", "", "x", None, 5, 1.5, b"2026-12-18T22:43:07Z", ["2026"], {}]


def test_parse_timestamp_gives_strptimes_answer_for_every_text():
    for text in EDGES:
        assert st.parse_timestamp(text) == _reference(text), repr(text)
    rng = random.Random(20261219)
    for _ in range(5000):  # every field in and out of its range
        text = "%04d-%02d-%02dT%02d:%02d:%02dZ" % (rng.randint(0, 9999), rng.randint(0, 13), rng.randint(0, 32),
                                                    rng.randint(0, 25), rng.randint(0, 61), rng.randint(0, 62))
        assert st.parse_timestamp(text) == _reference(text), text


def test_what_timestamp_writes_is_read_back(monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1797633787")
    assert st.parse_timestamp(st.timestamp()) == 1797633787.0
    monkeypatch.delenv("SOURCE_DATE_EPOCH")
    now = st.parse_timestamp(st.timestamp())
    assert abs(now - time.time()) < 5
