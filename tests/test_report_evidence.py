"""Evidence is a byte-level check of existing records. No Engine, catalog or case scripts required."""

import csv
import io
import json
import zipfile

import pytest

from os_optics_kit import build_report as br, report_evidence as ev, workflow_common as wc
from os_optics_kit.study import aggregate


def table(rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


@pytest.fixture
def evidence(tmp_path):
    root = tmp_path / "离线 数据"
    root.mkdir()
    project = wc.write_json(root / "A.json", {"focus": 1})
    source = wc.write_json(root / "图 表 (2)#1.json", {"count": 35})
    raw = root / "observations.csv"
    raw.write_bytes(b"x,y\n1,2\n")
    row = dict(id="one", subject="A", project=project.name, project_sha256=wc.sha256_file(project),
               metric="yield", stage="development", grid="16x16", cohort="M128", status="MEASURED",
               access="archive", value="35/128", numerator="35", denominator="128", unit="pieces",
               sources=f"{source.name} | {raw.name}", sha256=f"{wc.sha256_file(source)} | {wc.sha256_file(raw)}",
               assessment="", command="", notes="")
    rows = [row,
            dict(row, id="two", grid="32x32", cohort="M32", value="5/32", numerator="5", denominator="32",
                 sources=raw.name, sha256=wc.sha256_file(raw), access="engine", command="do not execute"),
            dict(row, id="three", stage="independent", cohort="M500", value="60/500", numerator="60",
                 denominator="500", access="external"),
            dict(row, id="four", status="MISSING", access="external", value="", numerator="", denominator="",
                 sources="", sha256="")]
    return root, rows


def test_portable_report(tmp_path, evidence, capsys, monkeypatch):
    root, rows = evidence
    index = root / "证据 表.csv"
    index.write_bytes(table(rows))
    dest = tmp_path / "便携 包.zip"
    out = tmp_path / "my report"
    (root / "unrelated.txt").write_bytes(b"private")
    monkeypatch.setattr(wc, "engine_identity", lambda: pytest.fail("a saved index must not start the Engine"))
    assert br.main(["--evidence", str(index), "--bundle", str(dest), "--out", str(out)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["evidence"] == {"items": 4, "missing": 1, "sources": 2, "subjects": 1}
    bundle = summary["bundle"]
    assert bundle["crc"] and bundle["files"] == 6 and bundle["links"] >= 4
    assert br.main(["--verify", str(dest), "--sha256", bundle["zip_sha256"]]) == 0
    assert json.loads(capsys.readouterr().out)["counts"] == summary["evidence"]
    extracted = tmp_path / "离线 检查"
    with zipfile.ZipFile(dest) as archive:
        assert not any("unrelated" in member for member in archive.namelist())
        assert "%20" in archive.read("report.md").decode("utf-8")
        archive.extractall(extracted)
    items = wc.read_json(extracted / "report.json")["evidence"]["items"]
    assert [r["cohort"] for r in items[:3]] == ["M128", "M32", "M500"]
    assert [r["grid"] for r in items[:2]] == ["16x16", "32x32"]
    assert items[-1]["value"] == "" and items[-1]["sources"] == []
    assert ev.verify_bundle(extracted, sha256=bundle["report_sha256"])["crc"] is None
    with pytest.raises(wc.WorkflowError, match="external SHA"):
        ev.verify_bundle(dest, sha256="0" * 64)
    (extracted / "evidence" / "observations.csv").write_bytes(b"x,y\n1,3\n")
    with pytest.raises(wc.WorkflowError, match="changed artifact"):
        ev.verify_bundle(extracted)


@pytest.mark.parametrize("changes,code", [
    ({"value": "35/32", "denominator": "32"}, "EVIDENCE_COUNT"),
    ({"numerator": "1"}, "EVIDENCE_COUNT"),
    ({"value": "35/32", "numerator": "", "denominator": ""}, "EVIDENCE_COUNT"),
    ({"status": "MISSING"}, "EVIDENCE_INVALID"),
    ({"sources": "observations.csv"}, "EVIDENCE_INVALID"),
    ({"value": ""}, "EVIDENCE_INVALID"),
    ({"project_sha256": "0" * 64}, "EVIDENCE_IDENTITY"),
    ({"sha256": "0" * 64 + " | " + "1" * 64}, "EVIDENCE_HASH"),
    ({"access": "other"}, "EVIDENCE_INVALID"),
    ({"sources": "../escape | observations.csv"}, "EVIDENCE_PATH"),
    ({"sources": "bad\\name | observations.csv"}, "EVIDENCE_PATH"),
])
def test_unusable_rows(evidence, changes, code):
    root, rows = evidence
    rows[0].update(changes)
    with pytest.raises(wc.WorkflowError) as error:
        ev.evidence_index(table(rows), root)
    assert error.value.code == code


def test_no_join_by_alias_or_cohort(evidence):
    root, rows = evidence
    other = wc.write_json(root / "also-A.json", {"focus": 2})
    with pytest.raises(wc.WorkflowError, match="subject"):
        ev.evidence_index(table(rows), root, subjects={"A": wc.sha256_file(other)})
    rows[1]["cohort"] = "M128"
    with pytest.raises(wc.WorkflowError, match="cohort"):
        ev.evidence_index(table(rows), root)
    rows[1].update(project=other.name, project_sha256=wc.sha256_file(other), cohort="M32")
    with pytest.raises(wc.WorkflowError, match="subject"):
        ev.evidence_index(table(rows), root)


def test_extraction_checks_index_and_links(evidence, tmp_path):
    root, rows = evidence
    index = root / "table.csv"
    index.write_bytes(table(rows))
    bundle = tmp_path / "check.zip"
    br.build_report([], evidence=index, out_dir=tmp_path / "r", bundle=bundle)
    copy = tmp_path / "copy"
    with zipfile.ZipFile(bundle) as z:
        z.extractall(copy)
    report = wc.read_json(copy / "report.json")
    report["evidence"]["items"][0]["value"] = "1/1"
    wc.write_json(copy / "report.json", report)
    with pytest.raises(wc.WorkflowError, match="rows"):
        ev.verify_bundle(copy)
    md = (copy / "report.md").read_bytes().replace(b"](evidence/A.json)", b"](evidence/gone)")
    (copy / "report.md").write_bytes(md)
    report["markdown_sha256"] = wc.sha256_bytes(md)
    wc.write_json(copy / "report.json", report)
    with pytest.raises(wc.WorkflowError, match="link"):
        ev.verify_bundle(copy)
    with zipfile.ZipFile(bundle, "a") as archive:
        archive.writestr("../outside", b"no")
    with pytest.raises(wc.WorkflowError, match="unsafe"):
        ev.verify_bundle(bundle)
    assert not (tmp_path / "outside").exists()


def test_study_fraction_and_identity_before_render():
    rows = [dict(sample_id=f"s{i}", outcome="PASS", feasible=True) for i in range(35)]
    study = {"base_project": {"project_hash": "original"}}
    summary = {"rows": rows, "counts": aggregate.counts(rows), "identity": {"base_project_hash": "original"},
               "best": {"sample_id": "s0", "outcome": "PASS"}}
    br._check_study(study, summary)
    summary["counts"]["pass_fraction"]["denominator"] = 32
    with pytest.raises(wc.WorkflowError, match="denominators"):
        br._check_study(study, summary)
    summary["counts"] = aggregate.counts(rows)
    summary["identity"]["base_project_hash"] = "new"
    with pytest.raises(wc.WorkflowError, match="base Project"):
        br._check_study(study, summary)
    summary["identity"]["base_project_hash"] = "original"
    rows[0]["feasible"] = False
    with pytest.raises(wc.WorkflowError, match="best sample"):
        br._check_study(study, summary)


def test_cli_rejects_mixed_modes(capsys):
    for argv in (["--verify", "a", "--out", "b"], ["--sha256", "a"], ["--bundle", "a"],
                 ["--disk-radius-mm", "1"], ["--radiometry", "a"]):
        assert br.main(argv) == 4
        assert json.loads(capsys.readouterr().err)["error"]["code"] == "BAD_ARGUMENT"


def test_corrupt_member_is_detected_by_crc(evidence, tmp_path):
    root, rows = evidence
    index = root / "items.csv"
    index.write_bytes(table(rows))
    original, corrupt = tmp_path / "verified.zip", tmp_path / "changed.zip"
    br.build_report([], evidence=index, out_dir=tmp_path / "output", bundle=original)
    with zipfile.ZipFile(original) as src, zipfile.ZipFile(corrupt, "w", compression=zipfile.ZIP_STORED) as dst:
        for name in src.namelist():
            dst.writestr(name, src.read(name))
    raw = (root / "observations.csv").read_bytes()
    corrupt.write_bytes(corrupt.read_bytes().replace(raw, raw.upper()))
    with pytest.raises(zipfile.BadZipFile, match="CRC"):
        ev.verify_bundle(corrupt)


def test_a_report_cannot_clobber_a_source(evidence):
    root, rows = evidence
    dest = root / "report.json"
    dest.write_bytes(b"source")
    rows[0].update(sources=dest.name, sha256=wc.sha256_file(dest))
    index = root / "index.csv"
    index.write_bytes(table(rows))
    with pytest.raises(wc.WorkflowError) as error:
        br.build_report([], out_dir=root, evidence=index)
    assert error.value.code == "OUTPUT_IS_INPUT"
    assert dest.read_bytes() == b"source"


@pytest.mark.parametrize("as_zip", [True, False])
def test_markdown_must_describe_the_verified_index(evidence, tmp_path, as_zip):
    root, rows = evidence
    rows[0].update(assessment="UNMET", command="measure | summarize", metric="T|S")
    index = root / "table.csv"
    index.write_bytes(table(rows))
    bundle = tmp_path / "correct.zip"
    br.build_report([], evidence=index, out_dir=tmp_path / "report", bundle=bundle)
    with zipfile.ZipFile(bundle) as z:
        files = {name: z.read(name) for name in z.namelist()}
    markdown = files["report.md"]
    assert b"T&#124;S" in markdown and b"measure &#124; summarize" in markdown
    assert b"UNMET" in markdown
    files["report.md"] = markdown.replace(b"UNMET", b"MET")
    header = json.loads(files["report.json"])
    header["markdown_sha256"] = wc.sha256_bytes(files["report.md"])
    files["report.json"] = wc.json_text(header).encode("utf-8")
    mixed = tmp_path / ("mixed.zip" if as_zip else "mixed")
    if as_zip:
        with zipfile.ZipFile(mixed, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
    else:
        for name, data in files.items():
            path = mixed / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    with pytest.raises(wc.WorkflowError, match="verified evidence") as error:
        ev.verify_bundle(mixed)
    assert error.value.code == "BUNDLE_INVALID"


@pytest.mark.parametrize("extra", ["role", "sections", "current_project"])
def test_matched_markdown_and_json_cannot_add_unverified_claims(evidence, tmp_path, extra):
    root, rows = evidence
    index = root / "table.csv"
    index.write_bytes(table(rows))
    bundle = tmp_path / "check.zip"
    br.build_report([], evidence=index, out_dir=tmp_path / "report", bundle=bundle)
    copy = tmp_path / "extracted"
    with zipfile.ZipFile(bundle) as z:
        z.extractall(copy)
    report = wc.read_json(copy / "report.json")
    if extra == "role":
        report["artifacts"][0]["role"] = "All targets met"
    elif extra == "sections":
        report["sections"] = [{"title": "Results", "lines": ["All targets met"]}]
    else:
        report["current_project"] = "evidence/A.json"
    markdown = ("\n".join(br.render_markdown(report)) + "\n").encode("utf-8")
    (copy / "report.md").write_bytes(markdown)
    report["markdown_sha256"] = wc.sha256_bytes(markdown)
    wc.write_json(copy / "report.json", report)
    with pytest.raises(wc.WorkflowError) as error:
        ev.verify_bundle(copy)
    assert error.value.code == "BUNDLE_INVALID"
