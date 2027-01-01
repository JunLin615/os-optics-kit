"""Optional evidence limits on one window and one population at a time."""

from copy import deepcopy
import math

import pytest

from os_optics_kit.observation._support import measurement_support
from os_optics_kit.observation.search import compare
from os_optics_kit.observation.views import view_metrics
from tests.test_observation_views import WORLD, one, pupil, row


HALF = "max_half_relative_difference"


def test_launch_limits_use_existing_identities_and_need_no_half_sample(monkeypatch):
    def forbidden(*args):
        pytest.fail("unrequested half-sample calculation")

    monkeypatch.setattr("os_optics_kit.observation.views.metrics._half_sample", forbidden)
    rows = [row(0, spectral_index=0, path_id="a"), row(0, spectral_index=0, path_id="b"),
            row(0, spectral_index=1), row(1)]
    original = view_metrics(rows)
    assert view_metrics(rows, {"sampling_policy": {}}) == original
    assert "sampling_policy" not in original["views"][0]["quality"]
    item = one(rows, sampling_policy={"min_samples": 2})
    assert item["quality"]["decision_supported"]
    assert item["crossings"] == 4 and item["samples"] == 2
    assert item["quality"]["sampling_policy"] == {
        "total": {"min_samples": {"threshold": 2, "value": 2, "state": "met"}}}
    assert not one(rows, sampling_policy={"min_samples": 3})["quality"]["decision_supported"]
    item = one(rows, sampling_policy={"min_effective_samples": 1.7})
    assert item["effective_samples"] == pytest.approx(16 / 10)
    assert item["quality"]["issues"] == ["min_effective_samples_missed"]
    assert not item["quality"]["decision_supported"]
    assert one(rows, sampling_policy={"min_effective_samples": 1.6})["quality"]["decision_supported"]
    assert not one([row()], sampling_policy={"min_samples": 0})["quality"]["decision_supported"]


def test_half_limit_uses_each_full_power_and_respects_explicit_disable(monkeypatch):
    rows = [row(i, sample_count=4, label="signal" if i < 2 else "stray") for i in range(4)]
    options = {"main_classes": ["signal"], "sampling_policy": {HALF: 0}}
    item = one(rows, **options)
    assert item["half_sample"]["difference_W"] == 0
    assert item["half_sample"]["main_difference_W"] == 2
    q = item["quality"]
    assert q["sampling_policy"]["total"][HALF] == {"threshold": 0, "value": 0, "state": "met"}
    assert q["sampling_policy"]["main"][HALF] == {"threshold": 0, "value": 1, "state": "missed"}
    assert q["decision_supported"] and not q["main_decision_supported"]
    assert q["main_issues"] == [HALF + "_missed"]

    def forbidden(*args):
        pytest.fail("disabled half-sample calculation")

    monkeypatch.setattr("os_optics_kit.observation.views.metrics._half_sample", forbidden)
    item = one(rows, half_sample=False, **options)
    assert "half_sample" not in item
    for checks in item["quality"]["sampling_policy"].values():
        assert checks[HALF] == {"threshold": 0, "value": None, "state": "undecided", "reason": "half_sample disabled"}
    assert not item["quality"]["decision_supported"] and not item["quality"]["main_decision_supported"]
    check = {"applicability": "partial", "coverage": {"limited_views": ["all"]}, "result": {"views": [item]}}
    assert measurement_support(check, ("result", "views", 0, "main_samples")) == "supported"
    assert measurement_support(check, ("result", "views", 0, "main_power_W")) == "partial"


def test_insufficient_total_does_not_remove_a_balanced_signal():
    rows = [row(0), row(2), row(3, label="stray", watts=6)]
    item = one(rows, sample_counts={"s": 4}, sampling_policy={HALF: 0.5}, main_classes=["signal"])
    q = item["quality"]
    assert q["sampling_policy"]["total"][HALF]["value"] == 0.75
    assert q["sampling_policy"]["main"][HALF]["value"] == 0
    assert not q["decision_supported"] and q["main_decision_supported"]
    assert one(rows, sample_counts={"s": 4}, sampling_policy={HALF: 0.75})["quality"]["decision_supported"]
    check = {"result": {"views": [item]}}
    assert measurement_support(check, ("result", "views", 0, "main_power_W")) == "supported"
    assert measurement_support(check, ("result", "views", 0, "main_share")) == "partial"
    assert measurement_support(check, ("result", "views", 0, "quality", "sampling_policy", "main", HALF)) == "supported"


@pytest.mark.parametrize(("rows", "reason"), [
    ([row(0), row(1)], "missing or inconsistent sample count"),
    ([row(0, sample_count=3), row(1, sample_count=3)], "even counts"),
    ([row(0, sample_count=4, samples_traced=2)], "incomplete launch sequence"),
    ([row(0, sample_count=4, watts=0)], "zero full-sample power"),
    ([row(0, source_id=None)], "missing launch identity"),
    ([], "no recorded crossings"),
])
def test_unknown_half_is_never_interpreted_as_zero(rows, reason):
    q = one(rows, sampling_policy={HALF: 1})["quality"]
    check = q["sampling_policy"]["total"][HALF]
    assert check["state"] == "undecided" and check["value"] is None and reason in check["reason"]
    assert not q["decision_supported"] and HALF + "_unavailable" in q["issues"]


def test_zero_power_does_not_explain_missing_launch_identities():
    policy = {"min_samples": 2, "min_effective_samples": 2}
    anonymous = one([row(0, watts=0, source_id=None)], sampling_policy=policy)
    checks = anonymous["quality"]["sampling_policy"]["total"]
    assert all(check["reason"] == "missing launch identity" for check in checks.values())
    dark = one([row(0, watts=0), row(1, watts=0)], sampling_policy=policy)
    checks = dark["quality"]["sampling_policy"]["total"]
    assert checks["min_samples"]["state"] == "met" and not dark["quality"]["decision_supported"]
    assert checks["min_effective_samples"]["reason"] == "zero full-sample power"


def test_unresolved_geometry_counts_and_classification_are_local():
    policy = {"min_samples": 2, "min_effective_samples": 2, HALF: 0.1}
    rows = [row(i, x=-3, sample_count=4, label="unknown") for i in (0, 2)]
    rows += [row(0, x=3, source_id=None)]
    result = view_metrics(rows, {"main_classes": ["signal"], "views": [WORLD, pupil(-3), pupil(3)],
                                 "sampling_policy": policy})
    missing, unclassified, anonymous = [v["quality"] for v in result["views"]]
    assert unclassified["decision_supported"] and not unclassified["main_decision_supported"]
    for q, key in [(missing, "total"), (missing, "main"), (unclassified, "main"), (anonymous, "total")]:
        checks = q["sampling_policy"][key]
        assert checks.keys() == policy.keys()
        assert all(c["state"] == "undecided" and c["value"] is None and c["reason"] for c in checks.values())


def test_local_sample_limits_restrict_search_but_keep_counts_and_other_windows():
    rows = [row(i, x=x, sample_count=8, label="signal" if i < 6 else "stray")
            for i, x in enumerate([-3, -3, 3, 3, -3, -3, 3, 3])]
    options = {"main_classes": ["signal"], "views": [pupil(-3), pupil(3, region="outside")],
               "region_mm": [-5, -5, 5, 5], "photometry": {"quadrature": [1, 2, 4]},
               "sampling_policy": {"min_samples": 3, "min_effective_samples": 2, HALF: 0.25}}
    original = deepcopy((rows, options))
    result = view_metrics(rows, options)
    assert (rows, options) == original
    assert result["summary"]["quality"] == {
        "inside_decision_supported": True, "outside_decision_supported": True, "outside_main_decision_supported": False}
    assert result["views"][1]["photometry"]["main_irradiance_W_m2"] > 0
    assert result["views"][1]["quality"]["main_issues"] == ["min_samples_missed", HALF + "_missed"]

    def can_rank(path, unit="W"):
        check = {"status": "ok", "result": result}
        spec = {"path": "checks.eye.result." + path, "unit": unit, "goal": "max"}
        if "*" in path:
            spec["reduce"] = "min"
        return compare([{"id": "a", "report": {"checks": {"eye": check}}}], {"metric": spec})["best"] == "a"

    assert can_rank("views.0.main_power_W") and can_rank("views.1.power_W")
    assert can_rank("summary.min_power_W") and can_rank("summary.outside_max_power_W")
    assert not can_rank("views.1.main_power_W") and not can_rank("views.*.main_power_W")
    assert not can_rank("views.1.photometry.main_irradiance_W_m2", "W/m2")
    assert not can_rank("summary.outside_max_main_power_W")
    assert can_rank("views.*.main_samples", "1") and can_rank("views.1.main_effective_samples", "1")
    policy = "views.1.quality.sampling_policy."
    assert not can_rank(policy + "main." + HALF, "1")
    assert not can_rank(policy + "*." + HALF + ".value", "1")
    assert can_rank(policy + "total." + HALF, "1")
    assert can_rank(policy + "main.min_samples.value", "1")


@pytest.mark.parametrize("policy", [
    None, [], False, {"unknown": 1}, {"min_samples": 2.0}, {"min_samples": True}, {"min_samples": -1},
    {"min_effective_samples": -1}, {"min_effective_samples": math.inf}, {"min_effective_samples": False},
    {HALF: -0.1}, {HALF: math.nan}, {HALF: "0.1"}, {HALF: None},
])
def test_invalid_policy_is_explicit(policy):
    with pytest.raises(ValueError, match="sampling_policy"):
        view_metrics([], {"sampling_policy": policy})
