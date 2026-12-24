"""How the Live page draws a design (``live.scene_style``): what ``auto`` stands for, the setting one design keeps, the
command that reads and sets it, and what an open page is told. The page itself: ``test_live_scene_style_browser``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from os_optics_kit import live_tool
from os_optics_kit.live import registry, scene_style
from tests.test_live_provider import _hub

ROOT = Path(__file__).resolve().parents[1]
ALONG_X, ALONG_Z, OBLIQUE = (0.5, 0.5, 0.5, 0.5), (1.0, 0.0, 0.0, 0.0), (0.3826834, 0.0, 0.9238795, 0.0)


def _bundled(name: str) -> dict:
    return json.loads((ROOT / "cases" / name / "project.json").read_text(encoding="utf-8"))


def _project(*components: tuple, **more) -> dict:
    return {"components": [{"instance_id": f"C{n}", "optical_role": role, "nominal_pose": {
        "position_mm": [10.0 * n, 0.0, 0.0], "quaternion_wxyz": list(turn)}} for n, (role, turn) in enumerate(components)],
        "optical_models": [], "observations": [{"observation_id": "image"}], **more}


SOURCE = ("source", ALONG_X)
SPLIT = _project(SOURCE, ("splitter", OBLIQUE), ("mirror", ALONG_X), ("mirror", ALONG_Z))
FOLDED = _project(SOURCE, ("mirror", OBLIQUE), ("mirror", OBLIQUE), ("lens", ALONG_X))


@pytest.mark.parametrize("project, purpose, style", [
    # lens designs, whatever their fields, sources and folds, and whatever nobody described
    (_bundled("sonnar-telephoto-lens"), "", "optical"),
    (_bundled("aspheric-lens"), "wide-angle", "optical"),
    (_bundled("three-group-zoom"), "", "optical"),
    (_bundled("beam-expander"), "", "optical"),
    (_bundled("mirror-alignment"), "", "optical"),
    (_project(SOURCE, ("mirror", ALONG_X), ("mirror", ALONG_X)), "", "optical"),  # coaxial: nothing folds
    (_project(SOURCE, ("mirror", OBLIQUE), ("lens", ALONG_X)), "", "optical"),  # one fold alone is a weak hint
    (_project(SOURCE, ("splitter", OBLIQUE), ("lens", ALONG_X)), "Three-sensor camera lens", "optical"),  # as much for both
    (_project(), "", "optical"),
    (None, "", "optical"),
    # a laboratory context: said, declared or laid out
    (_bundled("beam-expander"), "Expander for the pump arm, on our optical table", "bench"),
    (_bundled("beam-expander"), "实验用扩束器", "bench"),
    (_project(SOURCE, ("lens", ALONG_X), design_intent="LAB_ASSEMBLY"), "", "bench"),
    (SPLIT, "", "bench"),
    (dict(SPLIT, design_intent="OPTICAL_SYSTEM"), "Michelson interferometer", "bench"),
    (FOLDED, "", "bench"),
    # the words alone do not make a bench of a lens, nor do words that say there is none
    (_bundled("sonnar-telephoto-lens"), "Lens for a laboratory camera", "optical"),
    (_bundled("beam-expander"), "Expander, not on an optical bench", "optical"),
    (_bundled("beam-expander"), "扩束器，不要实验平台", "optical"),
    (_bundled("beam-expander"), "Benchmark expander", "optical"),
])
def test_auto_weighs_what_a_design_says_of_itself_and_is_optical_when_it_says_nothing_clear(project, purpose, style):
    found, why = scene_style.infer(project, purpose)
    assert found == style, why
    assert why and all(isinstance(reason, str) for reason in why)


# ------------------------------------------------------------------------------------------------ one design's setting

def _file(folder: Path, name: str, document: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _case(channel: Path, case_id: str, path: Path, **more) -> None:
    registry.register(channel, case_id, path, path.read_bytes(), **more)


def _style(capsys, *argv) -> dict:
    code = live_tool.main(["case", "style", *map(str, argv)])
    out, err = capsys.readouterr()
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def designs(tmp_path):
    """A channel with two designs, an expander and an interferometer; and their Project files."""
    channel = tmp_path / "channel"
    expander = _file(tmp_path, "expander.json", _bundled("beam-expander"))
    split = _file(tmp_path, "split.json", SPLIT)
    _case(channel, "expander", expander)
    _case(channel, "split", split, title="Michelson")
    return channel, expander, split


def test_each_design_keeps_its_own_setting_and_nothing_else_of_it_changes(designs, capsys):
    channel, _expander, _split = designs
    kept = {path: path.read_bytes() for path in (channel / "designs").rglob("*") if path.is_file()}
    activity = registry.newest_mtime(*registry.case_folders(channel, "expander"))
    first = _style(capsys, "expander", "--channel", channel)
    assert (first["case_id"], first["setting"], first["style"]) == ("expander", "auto", "optical"), first
    assert "previous" not in first
    chosen = _style(capsys, "expander", "bench", "--channel", channel)
    assert (chosen["setting"], chosen["style"], chosen["previous"]) == ("bench", "bench", "auto"), chosen
    assert _style(capsys, "split", "optical", "--channel", channel)["style"] == "optical"
    # one back to auto: the other keeps its choice
    assert _style(capsys, "split", "auto", "--channel", channel)["style"] == "bench"
    assert _style(capsys, "expander", "--channel", channel)["style"] == "bench"
    # the design's records are untouched, so a style is no activity of the case
    assert {path: path.read_bytes() for path in (channel / "designs").rglob("*") if path.is_file()} == kept
    assert registry.newest_mtime(*registry.case_folders(channel, "expander")) == activity


def test_a_design_is_named_by_its_case_its_project_file_or_a_run_directory(designs, tmp_path, capsys, monkeypatch):
    channel, expander, _split = designs
    monkeypatch.setenv("OS_OPTICS_KIT_LIVE_CHANNEL", str(channel))
    assert _style(capsys, expander, "bench")["case_id"] == "expander"
    run = tmp_path / "run"
    _file(run, "project.json", _bundled("beam-expander"))
    assert _style(capsys, run)["setting"] == "bench"
    # before its first run a design has its file's own record, which the case that runs the file then takes
    new = _file(tmp_path, "new.json", _bundled("ideal-lens-focus"))
    before = _style(capsys, new, "bench")
    assert registry.read_case(channel, before["case_id"]) is None
    _case(channel, "focus", new, title="Focus")
    assert _style(capsys, "focus")["setting"] == "bench"
    assert _style(capsys, "focus", "auto")["style"] == "optical"
    assert _style(capsys, "focus")["setting"] == "auto"


def test_an_unreadable_record_is_auto_and_a_wrong_design_or_style_is_refused(designs, tmp_path, capsys):
    channel, _expander, _split = designs
    _style(capsys, "expander", "bench", "--channel", channel)
    scene_style.style_path(channel, "expander").write_text("{", encoding="utf-8")
    assert _style(capsys, "expander", "--channel", channel)["setting"] == "auto"
    for argv, code in ((["nowhere", "bench"], "CASE_NOT_FOUND"), (["expander", "studio"], "SCENE_STYLE_INVALID")):
        assert live_tool.main(["case", "style", *argv, "--channel", str(channel)]) == 4
        out, err = capsys.readouterr()
        assert (out, json.loads(err)["error"]["code"]) == ("", code)
    assert live_tool.main(["case", "style", "expander"]) == 4  # no channel named
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "USAGE"
    taken = tmp_path / "file"
    taken.write_text("", encoding="utf-8")
    assert live_tool.main(["case", "style", str(_expander), "bench", "--channel", str(taken)]) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "LIVE_CHANNEL_UNWRITABLE"


# --------------------------------------------------------------------------------------------------- what a page is told

def _told(hub) -> dict:
    hub._liveness_at = 0.0  # the hub looks again now, not within the second
    hub.poll_once()
    return {case["case_key"]: (case["scene_style"]["setting"], case["scene_style"]["style"])
            for case in hub.state()["cases"]}


def test_the_hub_tells_each_designs_style_a_change_of_it_and_the_current_versions(designs, tmp_path):
    import queue

    channel, _expander, _split = designs
    hub = _hub(channel)
    try:
        assert _told(hub) == {"expander": ("auto", "optical"), "split": ("auto", "bench")}
        page: queue.Queue = queue.Queue()
        hub.subscribe(page)
        scene_style.write_setting(channel, "expander", "bench")
        assert _told(hub) == {"expander": ("bench", "bench"), "split": ("auto", "bench")}
        [(_kind, message)] = [page.get_nowait() for _ in range(page.qsize())]
        assert (message["kind"], message["case_key"], message["case"]["scene_style"]["style"]) == \
            ("case", "expander", "bench")
        _told(hub)
        assert page.empty()  # told once
        # a version that becomes another kind of design is judged again
        _case(channel, "split", _file(tmp_path, "straight.json", _project(SOURCE, ("lens", ALONG_X))), title="Straight")
        assert _told(hub)["split"] == ("auto", "optical")
    finally:
        hub.close()
    again = _hub(channel)  # a viewer started later reads the same choices
    try:
        assert _told(again) == {"expander": ("bench", "bench"), "split": ("auto", "optical")}
    finally:
        again.close()


def test_the_scene_of_the_viewers_own_path_follows_its_design(designs, tmp_path):
    pytest.importorskip("os_optics")
    from os_optics_kit.live.hub import LiveHub
    from os_optics_kit.viewer import ViewerSession, resolve_target

    channel, _expander, _split = designs
    path = _file(tmp_path, "home.json", _bundled("beam-expander") | {"targets": []})
    with ViewerSession(resolve_target(path), poll_interval=60) as home:
        home.load_initial()
        hub = LiveHub(channel, home, stream_poll_interval=60)
        try:
            _told(hub)
            assert hub.state()["home"]["scene_style"]["style"] == "optical"
            scene_style.write_setting(channel, scene_style.design_key(channel, path), "bench")
            _told(hub)
            assert hub.state()["home"]["scene_style"]["style"] == "bench"
            _case(channel, "home", path)  # it runs as a case: the preview and the case are one design
            scene_style.write_setting(channel, "home", "optical")
            _told(hub)
            assert hub.state()["home"]["scene_style"]["setting"] == "optical"
        finally:
            hub.close()
