"""Verified pairs retain unresolved results and never align rows by their position."""

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.study.pairing import paired_counts


def test_pair_decisions_by_id():
    left = dict(a="PASS", b="FAIL", c="PASS", d="FAIL", e="UNKNOWN", f="PASS")
    right = dict(f="OUT_OF_MODEL", e="PASS", d="FAIL", c="FAIL", b="PASS", a="PASS")
    assert paired_counts(left, right) == {
        "n": 6, "same_pass": 1, "gain": 1, "loss": 1, "same_fail": 1, "unknown": 2,
        "pass_left": 3, "pass_right": 3, "gain_ids": ["b"], "loss_ids": ["c"],
    }


@pytest.mark.parametrize("left,right", [({}, {}), ({"a": "PASS"}, {"b": "PASS"})])
def test_refuse_unmatched_decisions(left, right):
    with pytest.raises(wc.WorkflowError, match="sample IDs"):
        paired_counts(left, right)
