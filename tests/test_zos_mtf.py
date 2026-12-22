"""Read direct FFT and interpolated scans in their own coordinates and units."""

from pathlib import Path

import pytest

from os_optics_kit import imaging_results as ir, interop, workflow_common as wc
from os_optics_kit.zos_mtf import mtf


DIRECT = """Field: 0.00 mm
Spatial Frequency   Sagittal   Tangential
0   1  1
10  .8 .8
Field: -2.00 mm
Spatial Frequency   Tangential   Sagittal
0   1  1
10  .6 .4
Field: -4.00 mm
Spatial Frequency   Tangential   Sagittal
0   1  1
10  .5 .5
"""
SCAN = """最大Y视场: 4.0000 毫米
空间频率数据: 10.0000 周期每 mm.
相对视场 子午 弧矢
0    .8 .8
.25  .2 .7
.5   .6 .3
.75  .4 .7
1    .5 .5
"""
FIELDS = [dict(object_y_mm=y, chief_y_mm=h) for y, h in [(0, 0), (-2, -.75), (-4, -1.8)]]
SETUP = dict(prescription_sha256="a"*64, version="build-A", distance_mm=20, focus_mm=.05, grid=128,
             waves=[[587.5618, 1]], chief_wave_index=1)


def source(root, path, text, fields, rows, **options):
    (root / path).write_bytes(text.encode("utf-16" if path.endswith(".txt") else "utf-8-sig"))
    return dict(**SETUP, path=path, sha256=interop.sha256_file(root / path), fields=fields, rows=rows, **options)


def request(root):
    return dict(direct=[source(root, "direct.txt", DIRECT, FIELDS, 2)],
                versus_field=[source(root, "scan.tsv", SCAN, FIELDS, 5, density=9)],
                frequencies_cyc_per_mm=[10])


def test_reversed_headers_and_local_dip_at_a_mapped_field(tmp_path):
    audit = mtf(request(tmp_path), tmp_path)
    assert audit["status"] == "COMPLETED"
    assert audit["sources"][0]["column_order"] == ["ST", "TS", "TS"]
    assert audit["sources"][1]["kind"] == "INTERPOLATED_FIELD_CURVE"
    assert audit["direct"][1]["S"] == .4 and audit["direct"][1]["T"] == .6
    assert audit["direct"][1]["angle_deg"] == pytest.approx(5.71059314)
    sag = next(d for d in audit["field_dips"] if d["direction"] == "S" and d["relative_field"] == .5)
    assert sag["coordinate"] == -2 and sag["interpolated"] == .3 and sag["chief_y_mm"] == -.75
    assert sag["rechecks"][0]["value"] == .4
    tan = next(d for d in audit["field_dips"] if d["direction"] == "T" and d["relative_field"] == .25)
    assert tan["interpolated"] == .2 and tan["chief_y_mm"] is None and not tan["rechecks"]
    assert audit["summary"]["minima"][0]["field"] == .3


def test_outer_warning_is_retained_separately_from_in_field_values(tmp_path):
    spec = request(tmp_path)
    text = "取样太低, 数据不准确!\n视场: -6.00 mm\n空间频率 子午 弧矢\n0 1 1\n10 .1 .2"
    spec["direct"].append(source(tmp_path, "outer.txt", text, [dict(object_y_mm=-6, chief_y_mm=-2)], 2))
    result = mtf(spec, tmp_path)
    assert result["sources"][1]["warnings"][0]["text"] == "取样太低, 数据不准确!"
    assert not result["direct"][-1]["in_scan"] and result["status"] == "UNKNOWN"
    assert result["summary"]["minima"][0]["direct"] == .4


@pytest.mark.parametrize("change", [
    dict(prescription_sha256="b"*64), dict(version="other"), dict(distance_mm=10), dict(focus_mm=.051),
    dict(waves=[[588, 1]]), dict(rows=6), dict(sha256="c"*64), dict(fields=FIELDS[::-1]),
    dict(fields=[FIELDS[0], dict(object_y_mm=-2, chief_y_mm=-1), FIELDS[2]]),
])
def test_mismatched_raw_pair_is_refused(tmp_path, change):
    spec = request(tmp_path)
    spec["versus_field"][0].update(change)
    with pytest.raises(ValueError):
        mtf(spec, tmp_path)


@pytest.mark.parametrize("text", [
    "Data for 0.4300 to 0.6000 μm.\n" + DIRECT, "Spatial Frequency: cycles/inch\n" + DIRECT,
    DIRECT.replace("0.00 mm", "-2.00 mm"), DIRECT.replace("Sagittal", "Tangential", 1),
    DIRECT.replace("10  .8", "10  NaN"), DIRECT.replace("10  .8", "0  .8"),
    DIRECT.replace("10  .8", "11  .8"), DIRECT.replace("10  .8 .8", ""),
])
def test_bad_headers_wrong_order_or_missing_samples_do_not_interpolate(tmp_path, text):
    spec = request(tmp_path)
    spec["direct"] = [source(tmp_path, "direct.txt", text, FIELDS, 2)]
    with pytest.raises(ValueError):
        mtf(spec, tmp_path)


def test_compare_saved_imaging_line_requires_identity_direction_and_wavelength(tmp_path):
    spec = request(tmp_path)
    path = Path(__file__).parent / "data" / "mtf-sonnar-imaging.json"
    doc = ir.load(path)
    identity = ir.identity(doc)
    run_identity = dict(engine_input_hash=identity["engine_input_hash"], result_hash=identity["run_result_hash"])
    entry = dict(**SETUP, path=str(path), sha256=interop.sha256_file(path), run_identity=run_identity,
                 line_id="SRC0#0", field=FIELDS[0])
    spec["engine_lines"] = [entry]
    results = mtf(spec, tmp_path)["engine_lines"][0]["comparisons"]
    assert {r["direction"] for r in results} == set(ir.DIRECTIONS)
    for row in results:
        value, state = ir.value_at(ir.curve(doc, entry["line_id"], direction=row["direction"]), 10)
        assert state == row["engine_status"]
        assert row["zos_minus_engine"] == pytest.approx(.8 - value)
    entry["run_identity"]["result_hash"] = "b" * 64
    with pytest.raises(wc.WorkflowError, match="differ"):
        mtf(spec, tmp_path)
    entry["run_identity"]["result_hash"] = identity["run_result_hash"]
    entry["waves"] = [[500, 1]]
    with pytest.raises(ValueError, match="matching conditions"):
        mtf(spec, tmp_path)
