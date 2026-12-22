"""Offline per-channel and screening tests. Fractions are synthetic."""

from copy import deepcopy
import json

import pytest

from os_optics_kit import interop, workflow_common as wc, zos
from os_optics_kit.zos_reli import proxy, reli


RX = "e" * 64
SETUP = dict(prescription_sha256=RX, version="build-A", distance_mm="inf", focus_mm=0)
WAVES = [[430, 1], [475, 2], [550, 3], [615, 2], [660, 1]]
HEADER = "case,kind,samp,field,angle,chief550,430,475,550,615,660\n"
AXIS = "A,original,80,1,0,0,1,1,1,1,1\n"


def source(tmp_path, body, filename="scan.csv"):
    path = tmp_path / filename
    path.write_text(body, encoding="utf-8-sig")
    return dict(**SETUP, path=filename, sha256=interop.sha256_file(path))


def spec(tmp_path, readings):
    return dict(waves=WAVES, chief_wave_index=3, sampling_requested=80, threshold=.4, heights_mm=[0, 2],
                sources=[source(tmp_path, HEADER + AXIS + readings)])


def test_means_are_per_field_with_independent_minima_and_a_sampled_rebound(tmp_path):
    request = spec(tmp_path,
                   "A,axisEFNO,80,1,0,0,2,2,2,2,2\n"
                   "A,scan,80,2,5,1,.3,.5,.45,.5,.5\n"
                   "A,scan,80,3,8,1.5,.5,.5,.38,.5,.5\n"
                   "A,scan,80,4,10,2,.6,.6,.6,.6,.6\n"
                   "A,scan,80,5,11,2.1,0,0,0,0,0\n")
    audit = reli(request, tmp_path)
    assert audit["summary"]["primary"] == "BELOW_AT_SAMPLES"
    assert audit["summary"]["weighted"] == "ABOVE_OR_EQUAL_AT_SAMPLES"
    assert [r["index"] for r in audit["waves"]] == [1, 2, 3, 4, 5]
    w = audit["channels"]["weighted"]
    assert w["points"] == 4 and w["zero_count"] == 0
    assert w["minimum"]["value"] == pytest.approx(.46)
    assert w["rebound"]["change"] == pytest.approx(.14)
    assert audit["readings"][1]["sampling_actual"] is None
    assert audit["readings"][-1]["zero_indices"] == [1, 2, 3, 4, 5]


def test_threshold_flip_and_repeated_zeros_keep_raw_channels(tmp_path):
    request = spec(tmp_path, "A,scan,80,2,10,2,.5,.5,.40001,.5,.5\n"
                             "A,scan,40,2,10,2,.5,.5,.39999,.5,.5\n")
    a = reli(request, tmp_path)
    assert a["status"] == "UNKNOWN" and a["summary"]["primary"] == "SAMPLING_SENSITIVE"
    assert a["channels"]["550"]["minimum"]["value"] == .40001
    assert len(a["channels"]["550"]["sampling_crossings"][0]) == 2
    request = spec(tmp_path, "A,scan,80,2,9,1.9,0,.6,.6,.6,.6\nA,scan,80,3,10,2,0,.6,.6,.6,.6\n")
    a = reli(request, tmp_path)
    assert a["channels"]["weighted"]["minimum"]["value"] > .4
    assert a["summary"]["weighted"] == "ZERO_REPORTED" and a["summary"]["primary"] == "ABOVE_OR_EQUAL_AT_SAMPLES"
    assert len(a["channels"]["430"]["zero_runs"][0]) == 2


def test_legacy_is_opaque_and_cli_never_replaces_a_report(tmp_path, capsys):
    request = spec(tmp_path, "")
    request["sources"] = [source(tmp_path, "field,Wave,RELI\n1,0,.9\n", "old.csv")]
    path = wc.write_json(tmp_path / "request.json", request)
    report = tmp_path / "audit.json"
    args = ["reli", str(path), "--out", str(report)]
    assert zos.main(args) == 2
    assert json.loads(capsys.readouterr().out)["summary"]["legacy_rows"] == 1
    audit = wc.read_json(report)
    assert audit["condition"]["version"] == "build-A" and not audit["readings"]
    assert audit["legacy_wave_zero"][0]["raw"]["RELI"] == ".9"
    assert audit["channels"]["weighted"]["minimum"] is None
    assert zos.main(args) == 4 and json.loads(capsys.readouterr().err)["error"]["code"] == "OUTPUT_EXISTS"


def test_readback_preserves_sampling_clamp_mapping_error_and_bad_mean(tmp_path):
    request = spec(tmp_path, "")
    raw = ("field,angle,chief_y,target_mm,sampling,sampling_actual,430,475,550,615,660,weighted,zero\n"
           "2,10,2.1,2,80,40,.5,.5,.5,.5,.5,.5,0\n")
    request["sources"] = [source(tmp_path, raw)]
    audit = reli(request, tmp_path)
    assert audit["readings"][0]["sampling_actual"] == 40 and audit["summary"]["primary"] == "UNMAPPED"
    request["sources"] = [source(tmp_path, raw.replace(",.5,0\n", ",.4,0\n"))]
    with pytest.raises(ValueError, match="weighted"):
        reli(request, tmp_path)
    request["sources"] = [source(tmp_path, raw.replace(",.5,0\n", ",nan,0\n"))]
    with pytest.raises(ValueError, match="weighted"):
        reli(request, tmp_path)


def test_mixed_identity_missing_color_and_invalid_axis_are_detected(tmp_path):
    request = spec(tmp_path, "A,scan,80,2,10,2,.5,.5,.5,.5,.5\n")
    request["sources"].append({**request["sources"][0], "focus_mm": .01})
    with pytest.raises(ValueError, match="identity mismatch"):
        reli(request, tmp_path)
    request["sources"] = [source(tmp_path, HEADER.replace("550,615", "545,615") + AXIS)]
    with pytest.raises(ValueError, match="missing explicit"):
        reli(request, tmp_path)
    request["sources"] = [source(tmp_path, HEADER + AXIS.replace("1,1,1,1,1", "1,1,.8,1,1"))]
    assert reli(request, tmp_path)["summary"]["primary"] == "AXIS_NOT_NORMALIZED"


def test_axial_efno_preserves_setting_and_rejects_conflicting_signs(tmp_path):
    path = tmp_path / "rim.csv"
    row = f"{RX},inf,0,1.24,1.26,75\n"
    path.write_text("rx,mm,focus,EFNO40,EFNO80,EFNO80_actual\n" + row + row)
    settings = dict(version="build-A", wave_index=3, field_index=1, wavelength_nm=550, prescription_sha256=RX)
    items = zos.read_efno(path, **settings)
    assert [(r["sampling_requested"], r["sampling_actual"], r["value"]) for r in items] == [
        (40, None, 1.24), (80, 75, 1.26)]
    assert items[0]["source_sha256"] == interop.sha256_file(path)
    with path.open("a") as f:
        f.write(row.replace("1.26", "1.25"))
    with pytest.raises(ValueError, match="conflicting"):
        zos.read_efno(path, **settings)


def proxy_spec():
    def row(key, angle, value, error):
        return dict(prescription_sha256=key * 64, angle_deg=angle, version="build-A", sampling_requested=80,
                    predicted=[value]*5, measured=[value + error]*5, zero_band=False)
    query = row("d", 15, .6, 0)
    del query["measured"]
    return dict(waves=WAVES, threshold=.4, guard=.01, version="build-A", proxy_version="local-1",
                source="user supplied measurements", sampling_requested=80,
                calibration=[row("a", 10, .3, .02), row("b", 30, .8, -.01)],
                holdout=[row("c", 20, .55, -.005)], queries=[query])


def test_proxy_holds_out_whole_prescriptions_and_never_refits_errors():
    spec = proxy_spec()
    result = proxy(spec)
    assert result["decisions"][0]["action"] == "SCREEN_ONLY"
    assert result["errors"]["calibration"]["max_abs_pp"] == pytest.approx(2)
    assert result["errors"]["holdout"]["max_abs_pp"] == pytest.approx(.5)
    spec["holdout"][0]["measured"] = [.7]*5
    result = proxy(spec)
    assert result["guard_used"] == pytest.approx(.02) and "HOLDOUT_ERROR" in result["decisions"][0]["reasons"]
    spec["holdout"][0]["Wave"] = 0
    with pytest.raises(ValueError, match="explicit"):
        proxy(spec)
    spec["holdout"] = deepcopy(spec["calibration"])
    with pytest.raises(ValueError, match="disjoint"):
        proxy(spec)


@pytest.mark.parametrize(("change", "reason"), [
    (dict(version="other"), "SETTINGS_CHANGED"), (dict(sampling_requested=120), "SETTINGS_CHANGED"),
    (dict(waves=WAVES[::-1]), "SETTINGS_CHANGED"),
    (dict(zero_band=True), "ZERO_BAND_OR_UNKNOWN"), (dict(predicted=[.6]*4), "MISSING_WAVELENGTH"),
    (dict(predicted=[.6, .6, .41, .6, .6]), "NEAR_THRESHOLD"), (dict(angle_deg=33), "EXTRAPOLATION"),
    (dict(predicted=[.82]*5), "EXTRAPOLATION"), (dict(predicted=[0]*5), "NONPOSITIVE"),
])
def test_proxy_escalates_to_measurement(change, reason):
    spec = proxy_spec()
    spec["queries"][0].update(change)
    audit = proxy(spec)
    assert audit["status"] == "UNKNOWN" and audit["decisions"][0]["action"] == "MEASURE_EXPLICITLY"
    assert reason in audit["decisions"][0]["reasons"]


def test_archived_wave_zero_declarations_stay_separate_from_named_channels(tmp_path):
    csv = ("field,angle,chief_y,sampling,436,486,546,587,656,weighted,zero,kind,target_mm,utc\n"
           "1,0,0,80,1,1,1,1,1,1,0,scan,0,now\n"
           "2,10,2,80,.2,.4,.6,.8,1,.6,0,scan,2,now\n")
    req = spec(tmp_path, "")
    req["waves"] = [[nm, 1] for nm in (436, 486, 546, 587, 656)]
    explicit = source(tmp_path, csv, "named.csv")
    legacy = {**source(tmp_path, csv, "old.csv"), "Wave": 0}
    req["sources"] = [legacy]
    audit = reli(req, tmp_path)
    assert audit["status"] == "UNKNOWN" and audit["summary"]["legacy_rows"] == 2
    assert audit["legacy_wave_zero"][1]["raw"]["546"] == ".6"
    req["sources"].append(explicit)
    audit = reli(req, tmp_path)
    assert audit["status"] == "COMPLETED" and audit["summary"]["explicit_rows"] == 2
    assert audit["channels"]["weighted"]["minimum"]["value"] == pytest.approx(.6)
    assert audit["channels"]["436"]["status"] == "BELOW_AT_SAMPLES"


@pytest.mark.parametrize("change", [dict(waves=WAVES[::-1]), dict(chief_wave_index=2)])
def test_reli_rejects_disagreeing_spectral_metadata(tmp_path, change):
    req = spec(tmp_path, "A,scan,80,2,10,2,.5,.5,.5,.5,.5\n")
    req["sources"][0].update(change)
    with pytest.raises(ValueError, match="identity"):
        reli(req, tmp_path)


@pytest.mark.parametrize(("column", "value"), [
    ("focus_mm", "0.3"), ("distance_mm", "50"), ("prescription_sha256", "a" * 64), ("chief_wave_index", "1"),
])
def test_reli_rejects_explicit_rows_from_another_setup(tmp_path, column, value):
    req = spec(tmp_path, "")
    csv = f"{column}," + HEADER + f"{value}," + AXIS
    req["sources"] = [source(tmp_path, csv)]
    with pytest.raises(ValueError, match="identity"):
        reli(req, tmp_path)


@pytest.mark.parametrize(("column", "value"), [("sampling", "40"), ("chief_y", "0.5")])
def test_conflicting_aliases_cannot_silently_replace_a_reading(tmp_path, column, value):
    req = spec(tmp_path, "")
    req["sources"] = [source(tmp_path, f"{column}," + HEADER + f"{value}," + AXIS)]
    with pytest.raises(ValueError, match="conflicting"):
        reli(req, tmp_path)


def test_review_one_sensitive_color_even_when_its_weighted_effect_cancels(tmp_path, capsys):
    req = spec(tmp_path, "A,scan,80,2,10,2,.5,.5,.5,.5,.5\n"
                         "A,scan,40,2,10,2,.3,.5,.5,.5,.7\n")
    audit = reli(req, tmp_path)
    assert audit["summary"]["primary"] == audit["summary"]["weighted"] == "ABOVE_OR_EQUAL_AT_SAMPLES"
    assert audit["channels"]["430"]["status"] == "SAMPLING_SENSITIVE"
    assert audit["status"] == "UNKNOWN" and audit["summary"]["review_channels"] == ["430"]
    assert audit["channels"]["430"]["minimum"]["value"] == .5
    path = wc.write_json(tmp_path / "request.json", req)
    assert zos.main(["reli", str(path), "--out", str(tmp_path / "audit.json")]) == 2
    assert json.loads(capsys.readouterr().out)["summary"]["review_channels"] == ["430"]
