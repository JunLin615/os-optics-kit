"""Offline tests of the output rule of scripts/released_viewer_check.py (no engine, no network, no browser).

Every test runs in disposable directories: a stand-in checkout replaces the repository root of the script, so a
regression can only ever touch files under pytest's temporary directory. The end-to-end run into a fresh evidence
directory (JSON record and revision screenshots) is a browser test in tests/test_viewer_browser.py.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "released_viewer_check.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("released_viewer_check_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rvc = _load_script()


def _alias(link: Path, target: Path) -> Path:
    """LINK names the directory TARGET: a symbolic link, or a junction on Windows without the symlink privilege."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("directory symbolic links are not available")
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    return link


def _snapshot(root: Path) -> dict:
    """Every entry below ROOT (links not followed): files with their bytes, directories, links with their target."""
    state = {}
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        for name in list(dirnames):
            path = base / name
            rel = path.relative_to(root).as_posix()
            if rvc._is_link(path):
                state[rel] = ("link", os.readlink(path) if path.is_symlink() else "junction")
                dirnames.remove(name)
            else:
                state[rel] = ("dir",)
        for name in filenames:
            path = base / name
            state[path.relative_to(root).as_posix()] = ("file", path.read_bytes())
    return state


@pytest.fixture
def area(tmp_path, monkeypatch):
    """A disposable stand-in checkout (with files that must survive) inside an otherwise empty area."""
    checkout = tmp_path / "area" / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text("[project]\nname = 'stand-in'\n", encoding="utf-8")
    (checkout / "src" / "keep.txt").write_text("checkout sentinel\n", encoding="utf-8")
    monkeypatch.setattr(rvc, "REPO_ROOT", checkout)

    def no_setup(*_args, **_kwargs):
        raise AssertionError("setup ran although the paths should have been refused")

    monkeypatch.setattr(rvc, "setup_product", no_setup)
    monkeypatch.setattr(rvc, "setup_harness", no_setup)
    return tmp_path / "area"


def _accepting(monkeypatch):
    """Let validation pass through to setup, then stop there (a setup error) so no network or browser is used."""
    monkeypatch.setattr(rvc, "find_browser", lambda _explicit: "chrome-stand-in")

    def stop(*_args, **_kwargs):
        raise rvc.SetupError("stopped by the test after the paths were accepted")

    monkeypatch.setattr(rvc, "setup_product", stop)


def _refused(capsys, argv: list[str]) -> str:
    status = rvc.main(argv)
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert status == rvc.SETUP_ERROR, printed
    assert printed.get("status") == "SETUP_ERROR", printed
    return printed["message"]


def _accepted(capsys, argv: list[str]) -> dict:
    status = rvc.main(argv)
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert status == rvc.SETUP_ERROR and printed["verdict"] == {"outcome": "setup_error"}, printed
    return json.loads(Path(printed["record"]).read_text(encoding="utf-8"))


def _index(out: Path) -> dict:
    return json.loads((out / rvc.EVIDENCE_INDEX).read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ unrelated content


def test_unrelated_populated_out_dir_is_refused_and_its_files_survive(area, capsys):
    out = area / "my-results"
    (out / "nested").mkdir(parents=True)
    (out / "sentinel.txt").write_text("not evidence\n", encoding="utf-8")
    (out / "nested" / "data.bin").write_bytes(b"\x00\x01")
    before = _snapshot(area)

    message = _refused(capsys, [str(out), "--work-dir", str(area / "work")])

    assert "is not empty and holds no evidence index" in message, message
    assert _snapshot(area) == before
    assert not (area / "work").exists()


@pytest.mark.parametrize("content", ["foreign-file", "foreign-in-indexed-dir", "link", "damaged-index", "escape"])
def test_earlier_evidence_dir_with_anything_unindexed_is_refused_untouched(area, capsys, content):
    out = area / "evidence"
    outside = area / "outside"
    outside.mkdir()
    (outside / "important.txt").write_text("outside sentinel\n", encoding="utf-8")
    out.mkdir()
    rvc.Evidence._write_index(out, set(), set())
    evidence = rvc.Evidence(out)
    evidence.path("engine/rev1-results-describe.json").write_text("{}\n", encoding="utf-8")
    evidence.path("rev1-saved-run.png").write_bytes(b"png")
    if content == "foreign-file":
        (out / "notes.txt").write_text("mine\n", encoding="utf-8")
    elif content == "foreign-in-indexed-dir":
        (out / "engine" / "mine.json").write_text("{}\n", encoding="utf-8")
    elif content == "link":
        _alias(out / "shortcut", outside)
    elif content == "damaged-index":
        (out / rvc.EVIDENCE_INDEX).write_text("{not json", encoding="utf-8")
    else:  # an index entry that leads out of the directory is not an index of this script
        index = _index(out)
        index["files"].append("../outside/important.txt")
        (out / rvc.EVIDENCE_INDEX).write_text(json.dumps(index), encoding="utf-8")
    before = _snapshot(area)

    _refused(capsys, [str(out), "--work-dir", str(area / "work")])

    assert _snapshot(area) == before
    assert (outside / "important.txt").read_text(encoding="utf-8") == "outside sentinel\n"


# ----------------------------------------------------------------------------------------------------- the checkout


@pytest.mark.parametrize("choice", ["checkout", "inside-new", "inside-existing", "parent", "relative", "dot-dot",
                                    "letter-case", "alias", "inside-alias", "alias-of-parent"])
def test_out_dir_on_inside_or_around_the_checkout_is_refused(area, capsys, monkeypatch, choice):
    checkout = rvc.REPO_ROOT
    if choice == "checkout":
        out = str(checkout)
    elif choice == "inside-new":
        out = str(checkout / "evidence")
    elif choice == "inside-existing":
        out = str(checkout / "src")
    elif choice == "parent":
        out = str(area)
    elif choice == "relative":
        monkeypatch.chdir(checkout / "src")
        out = ".."
    elif choice == "dot-dot":
        out = str(area / "elsewhere" / ".." / "checkout")
    elif choice == "letter-case":
        if os.name != "nt":
            pytest.skip("paths differing only in letter case name one directory on Windows only")
        out = str(checkout).swapcase()
    elif choice == "alias":
        out = str(_alias(area / "link-to-checkout", checkout))
    elif choice == "inside-alias":
        out = str(_alias(area / "link-to-checkout", checkout) / "evidence")
    else:
        out = str(_alias(area.parent / "link-to-area", area))
    before = _snapshot(area)

    message = _refused(capsys, [out, "--work-dir", str(area.parent / "work")])

    assert " is the checkout " in message or " contains the checkout " in message, message
    assert _snapshot(area) == before
    assert not (checkout / "evidence").exists()
    assert not (area.parent / "work").exists()


@pytest.mark.parametrize("choice", ["checkout", "inside", "parent", "alias"])
def test_work_dir_on_inside_or_around_the_checkout_is_refused(area, capsys, choice):
    checkout = rvc.REPO_ROOT
    work = {"checkout": lambda: checkout, "inside": lambda: checkout / "work", "parent": lambda: area,
            "alias": lambda: _alias(area / "link-to-checkout", checkout)}[choice]()
    before = _snapshot(area)

    message = _refused(capsys, [str(area.parent / "evidence"), "--work-dir", str(work)])

    assert message.startswith("--work-dir ") and (" is the checkout " in message or " contains the checkout " in message)
    assert _snapshot(area) == before
    assert not (area.parent / "evidence").exists()


def test_out_dir_inside_the_kit_source_is_refused(area, capsys):
    source = area / "kit-branch"
    (source / "tools").mkdir(parents=True)
    (source / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    before = _snapshot(area)

    message = _refused(capsys, [str(source / "evidence"), "--work-dir", str(area / "work"), "--kit-source", str(source)])

    assert " is --kit-source " in message, message
    assert _snapshot(area) == before


# ------------------------------------------------------------------------------------------- work and output overlap


@pytest.mark.parametrize("choice", ["same-new", "same-empty", "out-inside-work", "work-inside-out", "alias",
                                    "same-earlier-evidence", "work-inside-earlier-evidence"])
def test_overlapping_work_and_out_dirs_are_refused_and_contents_kept(area, capsys, choice):
    base = area / "runs"
    base.mkdir()
    (base / "sentinel.txt").write_text("runs sentinel\n", encoding="utf-8")
    evidence_dir = base / "evidence"
    if choice in ("same-empty", "alias"):
        evidence_dir.mkdir()
    if choice in ("same-earlier-evidence", "work-inside-earlier-evidence"):
        evidence_dir.mkdir()
        rvc.Evidence._write_index(evidence_dir, set(), set())
        rvc.Evidence(evidence_dir).path("rev1-saved-run.png").write_bytes(b"earlier screenshot")
    out, work = {
        "same-new": (evidence_dir, evidence_dir),
        "same-empty": (evidence_dir, evidence_dir),
        "out-inside-work": (base / "work" / "evidence", base / "work"),
        "work-inside-out": (evidence_dir, evidence_dir / "work"),
        "alias": (evidence_dir, None),
        "same-earlier-evidence": (evidence_dir, evidence_dir),
        "work-inside-earlier-evidence": (evidence_dir, evidence_dir / "work"),
    }[choice]
    if choice == "alias":
        work = _alias(base / "evidence-alias", evidence_dir)
    before = _snapshot(area)

    message = _refused(capsys, [str(out), "--work-dir", str(work)])

    assert "overlap (the same directory or one inside the other)" in message, message
    assert _snapshot(area) == before


def _spelled(path: Path, form: str) -> str:
    """PATH written another way that names the same place on Windows: an extended-length path or a UNC path through
    the administrative share of its drive."""
    if form == "extended":
        return "\\\\?\\" + str(path)
    drive, rest = os.path.splitdrive(str(path))
    return "\\\\localhost\\" + drive.rstrip(":") + "$" + rest


def _skip_unless_spelling_works(path: Path, form: str) -> None:
    if not os.path.isdir(_spelled(path, form)):
        pytest.skip(f"{form} spelling of {path} is not reachable here")


@pytest.mark.skipif(os.name != "nt", reason="extended-length and administrative-share spellings are Windows paths")
@pytest.mark.parametrize("form", ["extended", "admin-share"])
@pytest.mark.parametrize("spelled", ["work", "out"])
@pytest.mark.parametrize("layout", ["same-new", "out-inside-work", "work-inside-out", "both-new-out-inside-work"])
def test_new_work_and_out_dirs_spelled_another_way_are_refused(area, capsys, form, spelled, layout):
    # Neither directory exists yet, so neither has a file identity of its own and the names differ: the overlap is
    # found through the deepest existing ancestor (kit #68 review: \\?\ and \\localhost\X$ were accepted).
    base = area / "runs"
    base.mkdir()
    (base / "sentinel.txt").write_text("runs sentinel\n", encoding="utf-8")
    _skip_unless_spelling_works(base, form)
    if layout == "out-inside-work":
        (base / "w").mkdir()  # an existing, empty work directory; the evidence directory inside it is new
    out, work = {
        "same-new": (base / "nz", base / "nz"),
        "out-inside-work": (base / "w" / "evidence", base / "w"),
        "work-inside-out": (base / "nz", base / "nz" / "work"),
        "both-new-out-inside-work": (base / "nw" / "evidence", base / "nw"),
    }[layout]
    argv_out, argv_work = (str(out), _spelled(work, form)) if spelled == "work" else (_spelled(out, form), str(work))
    before = _snapshot(area)

    message = _refused(capsys, [argv_out, "--work-dir", argv_work])

    assert "overlap (the same directory or one inside the other)" in message, message
    assert _snapshot(area) == before


@pytest.mark.skipif(os.name != "nt", reason="extended-length and administrative-share spellings are Windows paths")
@pytest.mark.parametrize("form", ["extended", "admin-share"])
@pytest.mark.parametrize("choice", ["checkout", "new-inside", "parent"])
def test_checkout_spelled_another_way_is_refused(area, capsys, form, choice):
    checkout = rvc.REPO_ROOT
    _skip_unless_spelling_works(checkout, form)
    out = {"checkout": checkout, "new-inside": checkout / "new" / "evidence", "parent": area}[choice]
    before = _snapshot(area)

    message = _refused(capsys, [_spelled(out, form), "--work-dir", str(area.parent / "work")])

    assert " is the checkout " in message or " contains the checkout " in message, message
    assert _snapshot(area) == before
    assert not (area.parent / "work").exists()


@pytest.mark.skipif(os.name != "nt", reason="extended-length spellings are Windows paths")
def test_new_dirs_spelled_another_way_but_apart_are_accepted(area, capsys, monkeypatch):
    # The ancestor comparison only refuses real overlap: siblings under the same existing parent stay apart.
    _accepting(monkeypatch)
    base = area / "runs"
    base.mkdir()
    out = base / "evidence"

    record = _accepted(capsys, [_spelled(out, "extended"), "--work-dir", str(base / "evidence-work")])

    assert record["evidence_dir"]["was"] == "new"
    assert (base / "evidence-work").is_dir() and (out / "released-viewer-check.json").is_file()


def test_populated_work_dir_is_refused_and_kept(area, capsys):
    work = area / "work"
    (work / "case").mkdir(parents=True)
    (work / "case" / "project.json").write_text("{}\n", encoding="utf-8")
    before = _snapshot(area)

    message = _refused(capsys, [str(area / "evidence"), "--work-dir", str(work)])

    assert "--work-dir" in message and "not an empty directory" in message
    assert _snapshot(area) == before
    assert not (area / "evidence").exists()


# ------------------------------------------------------------------------------------------------- accepted paths


@pytest.mark.parametrize("choice", ["new-nested", "empty", "relative"])
def test_new_or_empty_out_dir_is_accepted_and_indexed(area, capsys, monkeypatch, choice):
    _accepting(monkeypatch)
    out = area / "a" / "b" / "evidence"
    argv_out = str(out)
    if choice == "empty":
        out.mkdir(parents=True)
    elif choice == "relative":
        monkeypatch.chdir(area)
        argv_out = os.path.join("a", "b", "evidence")
    (area / "sibling.txt").write_text("sibling sentinel\n", encoding="utf-8")

    record = _accepted(capsys, [argv_out, "--work-dir", str(area / "work")])

    assert record["setup_error"].startswith("stopped by the test")
    assert record["evidence_dir"]["was"] == ("empty" if choice == "empty" else "new")
    assert sorted(p.name for p in out.iterdir()) == [rvc.EVIDENCE_INDEX, "released-viewer-check.json"]
    assert _index(out)["files"] == ["released-viewer-check.json"]
    assert (area / "sibling.txt").read_text(encoding="utf-8") == "sibling sentinel\n"
    assert (area / "work").is_dir() and not any((area / "work").iterdir())
    assert (rvc.REPO_ROOT / "src" / "keep.txt").read_text(encoding="utf-8") == "checkout sentinel\n"


def test_earlier_evidence_dir_is_reused_removing_exactly_its_indexed_entries(area, capsys, monkeypatch):
    _accepting(monkeypatch)
    out = area / "evidence"
    _accepted(capsys, [str(out), "--work-dir", str(area / "work-1")])
    earlier = rvc.Evidence(out)  # as the browser harness writes: engine outputs, screenshots, the viewer log
    for rel in ("engine/rev1-results-describe.json", "engine/rev3-project-run.json", "rev1-saved-run.png",
                "rev2-project-edit-stale.png", "viewer.log"):
        earlier.path(rel).write_text(rel, encoding="utf-8")
    assert set(_index(out)["files"]) >= {"released-viewer-check.json", "viewer.log", "rev1-saved-run.png"}

    record = _accepted(capsys, [str(out), "--work-dir", str(area / "work-2")])

    assert record["evidence_dir"] == {"was": "reuse", "removed_from_earlier_run": 6, "index": rvc.EVIDENCE_INDEX}
    assert sorted(p.name for p in out.iterdir()) == [rvc.EVIDENCE_INDEX, "released-viewer-check.json"]
    assert (_index(out)["files"], _index(out)["dirs"]) == (["released-viewer-check.json"], [])


def test_default_work_dir_is_new_and_removed(area, capsys, monkeypatch, tmp_path):
    _accepting(monkeypatch)
    made = []
    real_mkdtemp = rvc.tempfile.mkdtemp

    def mkdtemp(prefix=None):
        made.append(Path(real_mkdtemp(prefix=prefix, dir=tmp_path)))
        return str(made[-1])

    monkeypatch.setattr(rvc.tempfile, "mkdtemp", mkdtemp)

    _accepted(capsys, [str(area / "evidence")])

    assert len(made) == 1 and not made[0].exists()


# ------------------------------------------------------------------------------------- errors after the validation


@pytest.mark.parametrize("given_work", [True, False], ids=["work-dir", "default-work-dir"])
@pytest.mark.parametrize("failure", ["out-populated", "out-not-created", "index-not-written"])
def test_a_failed_preparation_leaves_no_directory_of_its_own(area, capsys, monkeypatch, tmp_path, given_work, failure):
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(rvc.tempfile, "tempdir", str(temporary))
    out = area / "a" / "b" / "evidence"
    validate = rvc.validate_paths

    def then_changed(*args):  # something else writes there between the inspection and the preparation
        plan = validate(*args)
        if failure == "out-populated":
            out.mkdir(parents=True, exist_ok=True)
            (out / "sentinel.txt").write_text("not evidence\n", encoding="utf-8")
        elif failure == "out-not-created":
            (area / "a").write_text("a file where a parent directory should be\n", encoding="utf-8")
        return plan

    def full(*_args):
        raise OSError("No space left on device")

    monkeypatch.setattr(rvc, "validate_paths", then_changed)
    if failure == "index-not-written":
        monkeypatch.setattr(rvc.Evidence, "_write_index", staticmethod(full))
    before = _snapshot(tmp_path)

    _refused(capsys, [str(out), *(["--work-dir", str(area / "w" / "work")] if given_work else [])])

    left = {name: entry for name, entry in _snapshot(tmp_path).items() if name not in before}
    assert set(left) == {"out-populated": {"area/a", "area/a/b", "area/a/b/evidence", "area/a/b/evidence/sentinel.txt"},
                         "out-not-created": {"area/a"}, "index-not-written": set()}[failure]


@pytest.mark.parametrize("damage", ["missing", "damaged"])
def test_a_record_that_cannot_be_written_is_a_setup_error(area, capsys, monkeypatch, tmp_path, damage):
    _accepting(monkeypatch)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(rvc.tempfile, "tempdir", str(temporary))
    out = area / "evidence"

    def drive(work, *_args):
        (work / "product").mkdir()
        if damage == "missing":
            (out / rvc.EVIDENCE_INDEX).unlink()
        else:
            (out / rvc.EVIDENCE_INDEX).write_text("{not json", encoding="utf-8")
        raise rvc.SetupError("the drive stopped")

    monkeypatch.setattr(rvc, "setup_product", drive)

    status = rvc.main([str(out)])

    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (status, printed["status"]) == (rvc.SETUP_ERROR, "SETUP_ERROR"), printed
    assert "missing or damaged" in printed["message"] and printed["setup_error"] == "the drive stopped", printed
    assert not any(temporary.iterdir())


# ---------------------------------------------------------------------------------------------- the evidence index


@pytest.mark.parametrize("rel", ["../x.json", "engine/../../x.json", "/abs.json", "a\\b.json", "C:x.json", "",
                                 rvc.EVIDENCE_INDEX, "engine//x.json", "./x.json"])
def test_evidence_paths_stay_plain_names_inside_the_directory(tmp_path, rel):
    rvc.Evidence._write_index(tmp_path, set(), set())
    with pytest.raises(rvc.SetupError):
        rvc.Evidence(tmp_path).path(rel)


def test_evidence_path_never_writes_through_a_link(tmp_path):
    out, outside = tmp_path / "evidence", tmp_path / "outside"
    out.mkdir()
    outside.mkdir()
    rvc.Evidence._write_index(out, set(), set())
    _alias(out / "engine", outside)
    with pytest.raises(rvc.SetupError):
        rvc.Evidence(out).path("engine/x.json")
    assert list(outside.iterdir()) == []


# --------------------------------------------------------------------------------------- what the page is checked for


@pytest.mark.parametrize(("execution", "expected"), [
    ({"outcome": "COMPLETED", "requirement_outcome": "PASS"}, "PASS"),
    (None, "NOT_COMPUTED"),  # a stale run or a geometry preview: the outcome of the target summary
])
def test_the_requirement_outcome_of_the_page_is_compared(execution, expected):
    api = rvc._api_summary({"snapshot": {"execution": execution,
                                         "target_summary": {"requirement_outcome": expected}}})
    pill = {"hidden": True, "text": "", "aria_hidden": "true"}
    observed = {"attrs": rvc._expected_attrs(api), "pills": dict.fromkeys(("mode", "freshness", "conserved"), pill),
                "frame": None, "hidden_with_text": [], "power_text": "", "body_text": ""}
    assert observed["attrs"]["data-requirement-outcome"] == expected

    def outcome():
        checks = rvc._dom_checks("R2", observed, api, computed=False, previous_total=None)
        return next(item["outcome"] for item in checks if item["id"] == "R2.state_attributes")

    assert outcome() == "pass"
    observed["attrs"]["data-requirement-outcome"] = "FAIL"
    assert outcome() == "fail"


@pytest.mark.parametrize(("camera_attr", "moved", "outcome"), [
    ("carried", False, "pass"), ("default", False, "fail"), ("", False, "fail"), ("carried", True, "fail")])
def test_a_kept_camera_is_one_the_page_carried_over(camera_attr, moved, outcome):
    camera = {"orthographic": True, "position": [100.0, 0.0, 0.0], "target": [0.0, 0.0, 0.0], "up": [0.0, 0.0, 1.0],
              "zoom": 1.0, "stage": [800, 600], "auto_framed": True}
    now = {**camera, "position": [0.0, 100.0, 0.0]} if moved else camera
    result = rvc._camera_check("R2", "kept", {"camera": now, "camera_attr": camera_attr}, {"camera": camera})
    assert (result["id"], result["outcome"]) == ("R2.camera_kept", outcome)
