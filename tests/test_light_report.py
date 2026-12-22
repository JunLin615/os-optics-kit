"""Archived radiometry is reduced without an Engine installation or a new trace."""

from __future__ import annotations

import json
import math

import pytest

from os_optics_kit import build_report
from os_optics_kit import workflow_common as wc
from os_optics_kit.light_report import add_light_diagnostics, light_report, render_light
from tests.workflow_fixtures import invoke


def _quantity(value, unit="sr"):
    return {"status": "MODELED", "value": value, "unit": unit, "basis": "analytic example"}


def _archive(values=(1, 0.9, 0.5), radii=(0, 0.4, 2), key="a"):
    samples = []
    for radius, sr in zip(radii, values, strict=True):
        samples.append({"radius_mm": radius, "acceptance": _quantity(sr),
                        "relative_illumination": _quantity(sr / values[0] if values[0] else 0, "1"),
                        "diagnostics": {"converged": True, "refinement_delta_sr": 0.001 if sr else 0.0,
                                        "split_chords": 0, "missed_nodes": 0}})
    return {"model": "direct_incoherent_radiometry", "method": "reverse_chords", "request_hash": key * 64,
            "observation_id": "image", "conditions": {
                "rotational_symmetry": True, "illumination": "uniform_unpolarized_radiance",
                "image_plane": "extended_before_detector",
                "normalization": "sum_of_weighted_acceptances", "half_angle_deg": 65,
                "hood_reference": "first_surface_vertex", "hood_shape": "circle",
                "hood": {"radius_mm": 5, "setback_mm": 0.2}, "spectrum": [{"wavelength_nm": 550, "weight": 1}]},
            "sampling": {"rows": 16, "chord_segments": 32, "quadrature_order": 8,
                         "boundary_iterations": 12, "relative_tolerance": 0.01},
            "axis_acceptance": _quantity(values[0]), "samples": samples}


def _report(tmp_path, *documents, **kwargs):
    files = [wc.write_json(tmp_path / f"{i}.json", d) for i, d in enumerate(documents)]
    return light_report(files, 2, **kwargs)


def _line_archive():
    """Nonuniform spectral power and unequal axial acceptance preclude averaging line ratios."""
    doc = _archive()
    spectrum = [{"wavelength_nm": 550, "weight": 0.75}, {"wavelength_nm": 600, "weight": 0.25}]
    doc["conditions"]["spectrum"] = spectrum
    levels = [(1.2, 0.4), (1.1, 0.3), (0.4, 0.8)]
    for sample, values in zip(doc["samples"], levels, strict=True):
        sample["lines"] = [
            {**line, "acceptance": _quantity(sr), "relative_illumination": _quantity(sr / axis, "1"),
             "diagnostics": dict(sample["diagnostics"])}
            for line, sr, axis in zip(spectrum, values, levels[0], strict=True)
        ]
    return doc


def test_validate_by_wavelength_and_keep_aggregate_archives_readable(tmp_path):
    doc = _line_archive()
    doc["samples"][1]["lines"].reverse()
    aggregate = _archive()
    aggregate["conditions"]["spectrum"] = doc["conditions"]["spectrum"]
    full, legacy = _report(tmp_path, doc, aggregate)["profiles"]
    assert full["samples"][-1]["relative_illumination"] == 0.5
    assert full["disk"]["integral_mm2_sr"] == pytest.approx(8 * math.pi / 3)
    assert legacy["disk"]["change_pct"] == 0
    assert full["warnings"] == legacy["warnings"] == []


@pytest.mark.parametrize("fault", [
    "missing", "partial", "duplicate", "different_wavelength", "swapped_weights", "value", "ratio", "delta",
    "unresolved", "unit",
])
def test_refuse_inconsistent_line_details_even_with_valid_aggregates(tmp_path, fault):
    doc = _line_archive()
    sample = doc["samples"][1]
    lines = sample["lines"]
    if fault == "missing":
        lines.pop()
    elif fault == "partial":
        del sample["lines"]
    elif fault == "duplicate":
        lines[1] = lines[0]
    elif fault == "different_wavelength":
        lines[0]["wavelength_nm"] = 570
    elif fault == "swapped_weights":
        lines[0]["weight"], lines[1]["weight"] = lines[1]["weight"], lines[0]["weight"]
    elif fault == "value":
        lines[1]["acceptance"]["value"] = 0.1
        lines[1]["relative_illumination"]["value"] = 0.25
    elif fault == "ratio":
        lines[1]["relative_illumination"]["value"] = 0.6
    elif fault == "delta":
        # The aggregate can hide cancellation of opposite line errors.
        lines[1]["diagnostics"]["refinement_delta_sr"] = 0.004
    elif fault == "unresolved":
        lines[1]["diagnostics"]["failed_intersections"] = 1
    elif fault == "unit":
        lines[1]["acceptance"]["unit"] = "W"
    with pytest.raises(wc.WorkflowError) as exc:
        _report(tmp_path, doc)
    assert exc.value.code == "RADIOMETRY_INVALID"


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("reason", ["INTERFACE_OUT_OF_SCOPE", "NOT_CONVERGED", "BOUNDED", "OUTSIDE_MODEL"])
def test_line_failure_blocks_stale_aggregate_without_reweighting(tmp_path, index, reason):
    doc = _line_archive()
    line = doc["samples"][index]["lines"][1]
    if reason == "INTERFACE_OUT_OF_SCOPE":
        line["acceptance"] = {"unit": "sr", "status": "UNAVAILABLE", "reason": reason}
        line["diagnostics"].update(converged=False, unknown_interfaces=4)
    elif reason == "NOT_CONVERGED":
        line["diagnostics"]["converged"] = False
    elif reason == "BOUNDED":
        line["acceptance"]["value_basis"] = {"kind": "LOWER_BOUND"}
    else:
        line["acceptance"]["value_basis"] = {"kind": "MODEL", "validity": [{"within": False}]}
    profile = _report(tmp_path, _line_archive(), doc)["profiles"][1]
    point = profile["samples"][index]
    assert point["acceptance_sr"] is None and point["acceptance_reason"] == reason
    assert point["relative_illumination"] is None and point["relative_reason"] == reason
    assert point["acceptance_change_pct"] is None
    assert profile["samples"][-1]["acceptance_sr"] == 0.5
    assert profile["samples"][-1]["relative_illumination"] == (None if index == 0 else 0.5)
    assert profile["disk"]["integral_mm2_sr"] is None and profile["disk"]["change_pct"] is None
    assert profile["warnings"] == ["RADIOMETRY_DISK_UNAVAILABLE", "RADIOMETRY_RATIO_UNAVAILABLE"]


def test_line_without_axis_can_still_contribute_to_absolute_acceptance(tmp_path):
    doc = _line_archive()
    doc["samples"][0]["lines"][0]["acceptance"] = _quantity(4 / 3)
    doc["samples"][0]["lines"][1]["acceptance"] = _quantity(0)
    doc["samples"][0]["lines"][1]["diagnostics"]["refinement_delta_sr"] = 0.0
    for sample in doc["samples"]:
        sample["lines"][0].pop("relative_illumination")
        sample["lines"][1]["relative_illumination"] = {"status": "UNAVAILABLE", "unit": "1",
                                                       "reason": "NO_AXIS_REFERENCE"}
    profile = _report(tmp_path, doc)["profiles"][0]
    assert profile["disk"]["status"] == "MODELED" and profile["warnings"] == []


def test_exact_integral_of_irregular_linear_profile_and_sampling_sensitivity(tmp_path):
    # E(r) = 1 - r/4, including a non-uniform interior node. Integrating a linear fit of rE would be wrong.
    data = _report(tmp_path, _archive(), _archive((1, 1, 1), key="b"))
    linear, uniform = data["profiles"]
    assert data["area_mm2"] == pytest.approx(4 * math.pi)
    assert linear["disk"]["integral_mm2_sr"] == pytest.approx(8 * math.pi / 3)
    assert linear["disk"]["radial_grid_delta_mm2_sr"] == pytest.approx(0)
    assert linear["disk"]["pupil_refinement_delta_mm2_sr"] == pytest.approx(0.004 * math.pi)
    assert uniform["disk"]["integral_mm2_sr"] == pytest.approx(4 * math.pi)
    assert uniform["disk"]["change_pct"] == pytest.approx(50)
    assert uniform["warnings"] == []


def test_disk_converges_to_parallel_circular_aperture_view_factor(tmp_path):
    # A radius-2 stop 3 mm from a radius-2 image circle. The exact integral for these
    # coaxial disks is pi²/2 * (17 - sqrt(17² - 4*2²*2²)) = pi² mm² sr.
    errors = []
    for intervals in (8, 16, 32):
        radii = [2 * i / intervals for i in range(intervals + 1)]
        values = [math.pi / 2 * (1 - (r * r + 5) / math.hypot(r * r + 5, 12)) for r in radii]
        doc = _archive(values, radii)
        doc["conditions"]["hood"] = None
        disk = _report(tmp_path, doc)["profiles"][0]["disk"]
        errors.append(abs(disk["integral_mm2_sr"] - math.pi**2))
    assert errors[2] < errors[1] / 3 < errors[0] / 9
    assert errors[2] < 0.001


def test_edge_ratio_and_area_follow_opposite_trends(tmp_path):
    data = _report(tmp_path, _archive(), _archive((0.8, 0.5, 0.52), key="b"))
    profile = data["profiles"][1]
    axis, inner, edge = profile["samples"]
    assert axis["acceptance_change_pct"] == pytest.approx(-20)
    assert inner["acceptance_change_pct"] == pytest.approx(-400 / 9)
    assert edge["acceptance_change_pct"] == pytest.approx(4)
    assert edge["relative_illumination"] == pytest.approx(0.65)
    assert edge["relative_change_pp"] == pytest.approx(15)
    assert profile["disk"]["change_pct"] < 0
    assert profile["disk"]["radial_grid_delta_mm2_sr"] > 0
    assert profile["warnings"] == ["EDGE_RATIO_UP_DISK_INTEGRAL_DOWN"]
    text = "\n".join(render_light(data))
    assert "edge/axis ratio rose" in text and "mm²·sr" in text and "acceptance (sr)" in text


@pytest.mark.parametrize("fault", ["missing", "zero", "unavailable", "not_converged", "no_sample"])
def test_no_ratios_without_a_usable_positive_axis_even_if_stale_ratios_exist(tmp_path, fault):
    doc = _archive((0, 0.2, 0.3)) if fault == "zero" else _archive()
    if fault == "missing":
        del doc["axis_acceptance"]
    elif fault == "unavailable":
        doc["axis_acceptance"] = {"status": "UNAVAILABLE", "unit": "sr", "reason": "AXIS_DARK"}
    elif fault == "not_converged":
        doc["samples"][0]["diagnostics"]["converged"] = False
    elif fault == "no_sample":
        doc["samples"].pop(0)
    data = _report(tmp_path, doc)
    profile = data["profiles"][0]
    assert all(s["relative_illumination"] is None and s["relative_reason"] for s in profile["samples"])
    assert profile["samples"][-1]["acceptance_sr"] is not None
    # The integral depends on absolute samples, never on a division by the axis.
    assert (profile["disk"]["integral_mm2_sr"] is None) == (fault in ("not_converged", "no_sample"))
    assert render_light(data)


@pytest.mark.parametrize("fault", ["unavailable", "bound", "unconverged", "outside"])
def test_do_not_bridge_unusable_points_or_compare_unavailable_integrals(tmp_path, fault):
    doc = _archive()
    mid = doc["samples"][1]
    if fault == "unavailable":
        mid["acceptance"] = {"unit": "sr", "status": "UNAVAILABLE", "reason": "NO_TRANSMISSION"}
    elif fault == "bound":
        mid["acceptance"].update(status="BOUNDED", bound="LOWER")
    elif fault == "unconverged":
        mid["diagnostics"]["converged"] = False
    else:
        mid["acceptance"]["value_basis"] = {"kind": "ESTIMATE", "validity": [{"within": False}]}
    profile = _report(tmp_path, _archive(), doc)["profiles"][1]
    assert profile["samples"][1]["acceptance_sr"] is None
    assert profile["samples"][1]["relative_illumination"] is None
    assert profile["samples"][-1]["relative_illumination"] == 0.5
    assert profile["disk"]["status"] == "UNAVAILABLE"
    assert profile["disk"]["change_pct"] is None
    assert profile["warnings"] == ["RADIOMETRY_DISK_UNAVAILABLE", "RADIOMETRY_RATIO_UNAVAILABLE"]


def test_unavailable_relative_value_does_not_discard_valid_absolute_acceptance(tmp_path):
    doc = _archive()
    doc["samples"][-1]["relative_illumination"] = {"unit": "1", "status": "UNAVAILABLE", "reason": "NO_AXIS_REFERENCE"}
    profile = _report(tmp_path, _archive((0, 0, 0)), doc)["profiles"][1]
    edge = profile["samples"][-1]
    assert edge["relative_reason"] == "NO_AXIS_REFERENCE" and edge["relative_change_pp"] is None
    assert edge["source_status"] == {"acceptance": "MODELED", "relative_illumination": "UNAVAILABLE"}
    assert edge["acceptance_sr"] == 0.5 and edge["acceptance_change_pct"] is None
    assert profile["disk"]["integral_mm2_sr"] > 0 and profile["disk"]["change_pct"] is None


def test_no_interpolation_across_an_unsampled_disk_or_invented_error_bound(tmp_path):
    doc = _archive()
    doc["samples"][1]["diagnostics"]["refinement_delta_sr"] = None
    disk = _report(tmp_path, doc)["profiles"][0]["disk"]
    assert disk["integral_mm2_sr"] > 0 and disk["pupil_refinement_delta_mm2_sr"] is None
    doc["samples"].pop(1)
    assert _report(tmp_path, doc)["profiles"][0]["disk"]["reason"] == "NO_INTERIOR_SAMPLE"


@pytest.mark.parametrize("field", ["half_angle_deg", "hood", "spectrum", "radii", "sampling", "observation_id"])
def test_comparison_requires_common_conditions_and_samples(tmp_path, field):
    doc = _archive()
    if field == "radii":
        doc["samples"][1]["radius_mm"] = 0.25
    elif field == "sampling":
        doc[field]["rows"] += 1
    elif field == "observation_id":
        doc[field] = "other"
    else:
        doc["conditions"][field] = {"half_angle_deg": 75, "hood": None,
                                    "spectrum": [{"wavelength_nm": 510, "weight": 1}]}[field]
    with pytest.raises(wc.WorkflowError) as exc:
        _report(tmp_path, _archive(), doc)
    assert exc.value.code == "RADIOMETRY_MISMATCH"


@pytest.mark.parametrize("field", ["unit", "ratio", "axis", "duplicate", "edge", "number", "method", "symmetry", "gap"])
def test_refuse_invalid_or_out_of_scope_data(tmp_path, field):
    doc = _archive()
    edge = doc["samples"][-1]
    if field == "unit":
        edge["acceptance"]["unit"] = "W"
    elif field == "ratio":
        edge["relative_illumination"]["value"] = 50
    elif field == "axis":
        doc["axis_acceptance"]["value"] = 0.7
    elif field == "duplicate":
        doc["samples"][1]["radius_mm"] = 0
    elif field == "edge":
        edge["radius_mm"] = 1.9
    elif field == "number":
        edge["acceptance"]["value"] = True
    elif field == "method":
        doc["method"] = "forward_annuli"
    elif field == "gap":
        edge["diagnostics"]["missed_nodes"] = 1
    else:
        doc["conditions"]["rotational_symmetry"] = False
    with pytest.raises(wc.WorkflowError) as exc:
        _report(tmp_path, doc)
    assert exc.value.code == "RADIOMETRY_INVALID"


def test_converged_refinement_difference_must_fit_relative_tolerance(tmp_path):
    doc = _archive()
    mid = doc["samples"][1]
    limit = doc["sampling"]["relative_tolerance"] * mid["acceptance"]["value"]
    mid["diagnostics"]["refinement_delta_sr"] = math.nextafter(limit, math.inf)
    assert _report(tmp_path, doc)["profiles"][0]["disk"]["status"] == "MODELED"
    mid["diagnostics"]["refinement_delta_sr"] = 0.2
    with pytest.raises(wc.WorkflowError, match="refinement_delta_sr") as exc:
        _report(tmp_path, doc)
    assert exc.value.code == "RADIOMETRY_INVALID"
    # The same difference is legitimate evidence of a failed check. Retain the other samples.
    mid["diagnostics"]["converged"] = False
    profile = _report(tmp_path, doc)["profiles"][0]
    assert profile["disk"]["status"] == "UNAVAILABLE"
    assert profile["samples"][1]["diagnostics"]["refinement_delta_sr"] == 0.2
    assert profile["samples"][2]["acceptance_sr"] == 0.5


@pytest.mark.parametrize("basis", [{"kind": "UNKNOWN"}, {}, {"kind": None}])
def test_refuse_unrecognized_quantity_basis(tmp_path, basis):
    doc = _archive()
    doc["samples"][1]["acceptance"]["value_basis"] = basis
    with pytest.raises(wc.WorkflowError, match="value_basis.kind") as exc:
        _report(tmp_path, doc)
    assert exc.value.code == "RADIOMETRY_INVALID"


@pytest.mark.parametrize("kind", ["MODEL", "LOWER_BOUND", "UPPER_BOUND", "ESTIMATE"])
def test_only_model_basis_can_contribute_to_disk(tmp_path, kind):
    doc = _archive()
    doc["samples"][1]["acceptance"]["value_basis"] = {
        "kind": kind, "validity": [{"parameter": "angle", "within": True}]}
    profile = _report(tmp_path, doc)["profiles"][0]
    assert (profile["disk"]["status"] == "MODELED") == (kind == "MODEL")


def test_diagnostics_count_affected_designs_and_retain_run_warnings(tmp_path):
    doc = _archive()
    doc["samples"][1]["diagnostics"]["converged"] = False
    data = _report(tmp_path, doc, doc)
    diagnostics = {"warnings": {"RUN_WARNING": 1}}
    add_light_diagnostics(diagnostics, data)
    assert diagnostics["warnings"] == {"RUN_WARNING": 1, "RADIOMETRY_DISK_UNAVAILABLE": 2,
                                       "RADIOMETRY_RATIO_UNAVAILABLE": 2}


def test_run_pairing_requires_verified_matching_input_in_order(tmp_path):
    run = {"label": "design", "identity": {"input_hash": "a" * 64}, "integrity": {"checked": True, "consistent": True}}
    assert _report(tmp_path, _archive(), runs=[run])["reference"] == "design"
    for invalid in ([], [run, run], [{**run, "integrity": {"checked": False}}], [{**run, "identity": {}}]):
        with pytest.raises(wc.WorkflowError):
            _report(tmp_path, _archive(), runs=invalid)
    with pytest.raises(wc.WorkflowError, match="verified run"):
        _report(tmp_path, _archive(key="b"), runs=[run])


def test_embedded_run_is_retained_and_disambiguates_matching_requests(tmp_path):
    doc = _archive()
    identity = {"input_hash": doc["request_hash"], "engine_input_hash": doc["request_hash"], "result_hash": "b" * 64,
                "project_hash": "c" * 64, "engine_build_id": "build-id", "catalog_version": None}
    doc["run"] = identity
    assert _report(tmp_path, doc)["profiles"][0]["run"] == identity
    run = {"identity": identity, "label": "reference", "integrity": {"checked": True, "consistent": True}}
    assert _report(tmp_path, doc, runs=[run])["profiles"][0]["run"] == identity
    for key in ("result_hash", "project_hash", "engine_build_id", "catalog_version"):
        other = {**run, "identity": {**identity, key: "d" * 64}}
        with pytest.raises(wc.WorkflowError, match="verified run"):
            _report(tmp_path, doc, runs=[other])
    doc["run"]["input_hash"] = "e" * 64
    with pytest.raises(wc.WorkflowError, match="request_hash"):
        _report(tmp_path, doc)


def test_report_cli_archives_inputs_and_writes_markdown_without_an_engine(tmp_path):
    a = wc.write_json(tmp_path / "a.json", _archive())
    b = wc.write_json(tmp_path / "b.json", _archive((0.8, 0.5, 0.52), key="b"))
    out = tmp_path / "out"
    args = ["--radiometry", str(a), "--radiometry", str(b), "--out", str(out)]
    code, _, _ = invoke(build_report.main, args)
    assert code == 4
    code, result, err = invoke(build_report.main, [*args, "--disk-radius-mm", "2"])
    assert code == 0, err
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert result["artifacts"] == 2
    assert result["diagnostics"]["warnings"]["EDGE_RATIO_UP_DISK_INTEGRAL_DOWN"] == 1
    assert {a["sha256"] for a in report["artifacts"]} == {wc.sha256_file(a), wc.sha256_file(b)}
    assert report["radiometry"]["profiles"][1]["disk"]["change_pct"] < 0
    assert "edge/axis ratio rose" in (out / "report.md").read_text(encoding="utf-8")
