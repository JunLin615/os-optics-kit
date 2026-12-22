"""Read direct FFT and interpolated scans in their own coordinates and units."""

import math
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
    "Data for 0.4400 μm.\n" + DIRECT, "Data for 440.0 to 660.0 nm.\n" + DIRECT,
    "Spatial Frequency (cycles/inch)\n" + DIRECT, DIRECT.replace("Spatial Frequency", "Frequency (lp/cm)"),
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


@pytest.mark.parametrize("unit", ["cycles/inch", "cycles/degree", "lp/cm", "周期/度"])
def test_wrong_frequency_unit_in_the_direct_column_heading_is_refused(tmp_path, unit):
    spec = request(tmp_path)
    text = DIRECT.replace("Spatial Frequency", f"Spatial Frequency ({unit})", 1)
    spec["direct"] = [source(tmp_path, "direct.txt", text, FIELDS, 2)]
    with pytest.raises(ValueError, match="cycles/mm"):
        mtf(spec, tmp_path)


@pytest.mark.parametrize("text", [
    SCAN.replace("毫米", "度"), SCAN.replace("10.0000 周期每 mm", "10.0000 周期每 度"),
    SCAN.replace("10.0000", "10,5000"), SCAN.replace("10.0000", "10e"),
])
def test_ambiguous_scan_frequency_or_inconsistent_field_unit_is_refused(tmp_path, text):
    spec = request(tmp_path)
    spec["versus_field"] = [source(tmp_path, "scan.tsv", text, FIELDS, 5, density=9)]
    with pytest.raises(ValueError):
        mtf(spec, tmp_path)


def test_chinese_units_and_unannotated_legacy_columns_remain_readable(tmp_path):
    spec = request(tmp_path)
    text = ("数据 0.5876 μm.\n空间频率:周期/mm.\n" + DIRECT.replace("Field: 0.00", "视场: -0.00")
            .replace("Spatial Frequency   Sagittal   Tangential", "空间频率\t  弧矢\t    子午")
            .replace("Spatial Frequency   Tangential   Sagittal", "空间频率\t  子午\t    弧矢"))
    spec["direct"] = [source(tmp_path, "direct.txt", text, FIELDS, 2)]
    audit = mtf(spec, tmp_path)
    assert audit["status"] == "COMPLETED"
    assert audit["direct"][1]["S"] == .4 and audit["direct"][1]["T"] == .6


@pytest.mark.parametrize("change", ["partial", "warning", "unknown", "unconverged", "unit", "monitor"])
def test_no_differences_for_incomplete_or_unreliable_engine_evidence(tmp_path, change):
    spec = request(tmp_path)
    doc = ir.load(Path(__file__).parent / "data" / "mtf-sonnar-imaging.json")
    identity = ir.identity(doc)
    if change == "partial":
        doc["execution"]["complete"] = False
    elif change == "warning":
        doc["issues"] = [dict(severity="WARNING", code="SYNTHETIC")]
    else:
        for q in doc["quantities"]:
            if q["quantity_id"].startswith("SRC0#0.mtf_"):
                if change == "unit":
                    q["unit"] = "%"
                elif change == "monitor":
                    q["scope"]["observation_id"] = "other_plane"
                elif change == "unknown":
                    q["state"] = "UNKNOWN"
                else:
                    q["convergence"]["converged"] = False
    path = wc.write_json(tmp_path / "analysis.json", doc)
    run_identity = dict(engine_input_hash=identity["engine_input_hash"], result_hash=identity["run_result_hash"])
    spec["engine_lines"] = [dict(**SETUP, path=path.name, sha256=interop.sha256_file(path), run_identity=run_identity,
                                 line_id="SRC0#0", field=FIELDS[0])]
    if change in ("unit", "monitor"):
        with pytest.raises(ValueError, match="Engine MTF"):
            mtf(spec, tmp_path)
        return
    audit = mtf(spec, tmp_path)
    assert audit["status"] == "UNKNOWN"
    assert all(row["zos_minus_engine"] is None for row in audit["engine_lines"][0]["comparisons"])


def test_two_frequencies_on_gaussian_profiles_at_infinity(tmp_path):
    # Gaussian line spread widths in mm. S is widest mid-field and T at the edge.
    widths = [(.001, .001), (.003, .002), (.002, .004)]
    fields = [dict(angle_deg=4*i, chief_y_mm=.6*i) for i in range(3)]

    def transfer(f, sigma):
        return math.exp(-2 * math.pi**2 * (f * sigma)**2)

    direct = ""
    for field, (s, t) in zip(fields, widths):
        direct += f"Field: {field['angle_deg']} degrees\nSpatial Frequency (cycles/mm) Sagittal Tangential\n"
        direct += "".join(f"{f} {transfer(f, s)} {transfer(f, t)}\n" for f in (0, 25, 50))
    scan = "Maximum Y Field: 8 degrees\n"
    for f in (50, 25):
        scan += f"Spatial Frequency: {f} cycles/mm\nRelative Field Tangential Sagittal\n"
        scan += "".join(f"{i/2} {transfer(f, t)} {transfer(f, s)}\n" for i, (s, t) in enumerate(widths))
    fft = source(tmp_path, "fft.txt", direct, fields, 3)
    versus = source(tmp_path, "field.txt", scan, fields, 3, density=9)
    fft["distance_mm"] = versus["distance_mm"] = "inf"
    spec = dict(direct=[fft], versus_field=[versus], frequencies_cyc_per_mm=[25, 50])
    audit = mtf(spec, tmp_path)
    assert audit["status"] == "COMPLETED"
    expected = [.8949091721, .8208687174, .6413806260, .4540407387]
    for key in ("direct", "field"):
        assert [row[key] for row in audit["summary"]["minima"]] == pytest.approx(expected)
    assert [dip["coordinate"] for dip in audit["field_dips"]] == [4, 8, 4, 8]
    assert [dip["rechecks"][0]["value"] for dip in audit["field_dips"]] == pytest.approx(expected)
