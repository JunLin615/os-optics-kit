"""Image Simulation at the Kit boundary: channel order, linear data, exposure and energy provenance."""

from __future__ import annotations

from importlib.util import find_spec
import json
import math
from types import SimpleNamespace

import pytest

from os_optics_kit import cli, image_simulation as image
from os_optics_kit.workflow_common import WorkflowError
from tests.workflow_fixtures import HAS_NUMPY

requires_image = pytest.mark.skipif(not (HAS_NUMPY and find_spec("PIL")), reason="needs NumPy and Pillow")


def arguments(input_path, run_path, output_path):
    return [
        "image", "simulate", str(run_path), str(input_path), "--monitor", "P", "--source", "SRC",
        "--field-width-deg", "2", "--field-height-deg", "1", "--rgb-wavelengths-nm", "650", "550", "450",
        "--width", "2", "--height", "1", "--pixel-pitch-mm", "0.02", "--out", str(output_path),
    ]


def test_help_and_validation_work_without_engine(tmp_path, capsys):
    assert cli.main(["image", "simulate", "--help"]) == 0
    assert "--rgb-wavelengths-nm" in capsys.readouterr().out
    argv = arguments(tmp_path / "scene.png", tmp_path / "run", tmp_path / "out")
    assert cli.main(argv + ["--source-subdivisions", "0"]) == 4
    assert "positive integer" in json.loads(capsys.readouterr().err)["error"]["message"]
    argv[argv.index("450")] = "650"
    assert cli.main(argv) == 4
    response = capsys.readouterr()
    assert response.out == ""
    assert json.loads(response.err)["error"]["code"] == "BAD_ARGUMENT"
    assert not (tmp_path / "out").exists()


def test_engine_feature_refusal_is_actionable(monkeypatch, tmp_path, capsys):
    import builtins

    real_import = builtins.__import__

    def unavailable(name, *args, **kwargs):
        if name == "os_optics.results.geometric_psf":
            raise ModuleNotFoundError(name, name=name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(image, "require_engine", lambda: "0.15.0")
    monkeypatch.setattr(builtins, "__import__", unavailable)
    with pytest.raises(WorkflowError) as caught:
        image._engine_api()
    assert caught.value.code == "ENGINE_FEATURE_UNAVAILABLE"
    assert caught.value.details["installed"] == "0.15.0"
    output = tmp_path / "out"
    assert cli.main(arguments(tmp_path / "scene.png", tmp_path / "run", output)) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == caught.value.code
    assert not output.exists()


@requires_image
def test_rgb_linear_weights_and_preview_exposure(tmp_path, capsys, monkeypatch):
    import numpy as np
    from PIL import Image

    run_path = tmp_path / "run"
    input_path = tmp_path / "chart.png"
    source = np.array([[[255, 128, 0], [0, 32, 255]]], dtype=np.uint8)
    Image.fromarray(source).save(input_path)
    run = SimpleNamespace(identity=lambda: {"run_result_hash": "example"})
    pixels = np.array([[[0.0, 0.125, 0.5], [0.25, 1e-10, 0.0]]])
    launched = np.array([1.0, 1.0, 1.0])
    transmitted = np.array([0.5, 0.5, 0.8])
    inside = pixels.sum(axis=(0, 1))
    rendered = SimpleNamespace(
        pixels=pixels, launched_weight=launched, transmitted_weight=transmitted,
        inside_weight=inside, outside_weight=transmitted - inside,
    )

    def trace(results, monitor, **options):
        assert (results, monitor, options["source_id"]) == (run, "P", "SRC")
        assert options["wavelengths_nm"] == (650, 550, 450)
        assert options["weighting"] == "uniform"
        assert options["launch_grid"] == 64
        np.testing.assert_array_equal(options["field_x_deg"], [-1, -0.5, 0, 0.5, 1])
        np.testing.assert_array_equal(options["field_y_deg"], [-0.5, -0.25, 0, 0.25, 0.5])
        return SimpleNamespace(
            wavelengths_nm=(450.0, 550.0, 650.0), field_x_deg=options["field_x_deg"],
            field_y_deg=options["field_y_deg"], launch_radius_beam_radii=5.0, pupil_basis="optical_envelope",
            cells=[SimpleNamespace(chief_uv_mm=(0.01 * y, -0.04 * x))
                   for y in options["field_y_deg"] for x in options["field_x_deg"] for _ in range(3)],
        )

    def render(grid, scene, **options):
        assert grid.wavelengths_nm == (450, 550, 650)
        assert options["field_extent_deg"] == (2, 1)
        assert options["detector_shape"] == (1, 2)
        assert options["center_uv_mm"] == (0, 0)
        assert options["pixel_pitch_mm"] == 0.02
        np.testing.assert_allclose(scene, [[[0, 0.21586050011389926, 1], [1, 0.014443843596092545, 0]]])
        return rendered

    monkeypatch.setattr(image, "resolve_run", lambda path, configuration: path)
    monkeypatch.setattr(image, "_engine_api", lambda: (lambda path, *, verify: run, trace, render))
    monkeypatch.setattr(image.wc, "engine_identity", lambda: {"engine_build_id": "example"})
    for exposure, expected_rgb in [(1, [188, 99, 0]), (2, [255, 137, 0])]:
        out = tmp_path / str(exposure)
        argv = arguments(input_path, run_path, out) + ["--weighting", "uniform", "--exposure", str(exposure)]
        assert cli.main(argv) == 0
        response = capsys.readouterr()
        summary = json.loads(response.out)
        assert summary["status"] == "COMPLETED"
        warning = json.loads(response.err)["warning"]
        assert warning["code"] == "SOURCE_GRID_COARSE"
        assert "center" in warning["message"] and "--source-subdivisions" in warning["message"]
        sampling = summary["source_sampling"]
        assert sampling["convergence_checked"] is False
        assert sampling["model"] == "pixel_midpoint"
        np.testing.assert_allclose(sampling["estimated_max_chief_step_xy_detector_pixels"], [2, 0.5])
        with np.load(out / image.LINEAR_FILE, allow_pickle=False) as arrays:
            np.testing.assert_array_equal(arrays["pixels"], pixels)
            np.testing.assert_array_equal(arrays["wavelengths_nm"], [450, 550, 650])
            assert arrays["pixels"].dtype == np.float64
            np.testing.assert_array_equal(arrays["inside_weight"], inside)
            np.testing.assert_array_equal(arrays["outside_weight"], transmitted - inside)
        with Image.open(out / image.PREVIEW_FILE) as preview:
            np.testing.assert_array_equal(np.asarray(preview)[0, 0], expected_rgb)
        manifest = json.loads((out / image.MANIFEST_FILE).read_text(encoding="utf-8"))
        assert manifest["source_sampling"] == sampling
        assert manifest["warnings"] == summary["warnings"] == [warning]
        assert manifest["input"]["rgb_wavelengths_nm"] == {"R": 650, "G": 550, "B": 450}
        assert manifest["input"]["sha256"] == image.wc.sha256_file(input_path)
        assert manifest["run"]["identity"]["run_result_hash"] == "example"
        assert manifest["geometry"]["launch_radius_beam_radii"] == 5
        assert manifest["geometry"]["weighting"] == "uniform"
        assert manifest["preview"]["linear_gain"] == exposure
        assert manifest["linear_image"]["sha256"] == image.wc.sha256_file(out / image.LINEAR_FILE)
        for channel in manifest["energy"]["per_wavelength"]:
            assert math.isclose(channel["inside_weight"] + channel["outside_weight"], channel["transmitted_weight"])
        assert cli.main(argv) == 4
        assert json.loads(capsys.readouterr().err)["error"]["code"] == "OUTPUT_EXISTS"

    # Reject an oversized expansion before tracing or allocating the refined raster.
    assert cli.main(argv + ["--overwrite", "--source-subdivisions", "1000000"]) == 4
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "BUDGET_EXCEEDED"


@requires_image
def test_midpoint_refinement_preserves_flat_density_and_inverted_edge(tmp_path, monkeypatch, capsys):
    """Exact point PSFs, four detector pitches per source pixel, no field or pupil error."""
    import numpy as np
    from PIL import Image

    render = pytest.importorskip("os_optics.results.geometric_scene").render_geometric_image
    run = SimpleNamespace(identity=lambda: {})

    def trace(results, monitor, **options):
        xs, ys = options["field_x_deg"], options["field_y_deg"]
        cells = []
        for y in ys:
            for x in xs:
                uv = (-8 * x, -8 * y)
                cells.extend([SimpleNamespace(chief_uv_mm=uv, uv_mm=np.array([uv]), weights=np.ones(1),
                                              launched_weight=1., untraced_weight=0.)] * 3)
        return SimpleNamespace(field_x_deg=xs, field_y_deg=ys, wavelengths_nm=(450., 550., 650.),
                               cells=cells, launch_radius_beam_radii=1., pupil_basis="optical_envelope")

    monkeypatch.setattr(image, "resolve_run", lambda path, configuration: path)
    monkeypatch.setattr(image, "_engine_api", lambda: (lambda path, *, verify: run, trace, render))
    monkeypatch.setattr(image.wc, "engine_identity", lambda: {})
    chart = tmp_path / "chart.png"
    rgb = np.full((2, 4, 3), 255, dtype=np.uint8)
    rgb[:, 2:, 0] = 0
    rgb[1:, :, 2] = 0
    Image.fromarray(rgb).save(chart)
    frames = {}
    for n in (1, 8, 16):
        out = tmp_path / str(n)
        argv = arguments(chart, tmp_path / "run", out)
        argv += ["--width", "16", "--height", "8", "--pixel-pitch-mm", "1", "--source-subdivisions", str(n)]
        assert cli.main(argv) == 0
        response = capsys.readouterr()
        summary = json.loads(response.out)
        sampling = summary["source_sampling"]
        assert sampling["shape_yx"] == [2 * n, 4 * n]
        assert sampling["subdivisions_per_axis"] == n
        assert sampling["convergence_checked"] is False
        if n > 1:
            assert summary["warnings"][0]["code"] == "SOURCE_GRID_UNVERIFIED"
        with np.load(out / image.LINEAR_FILE) as data:
            np.testing.assert_allclose(data["launched_weight"], [1, 2, 1])
            np.testing.assert_allclose(data["inside_weight"] + data["outside_weight"], [1, 2, 1])
            np.testing.assert_allclose(data["pixels"].sum(axis=(0, 1)), data["inside_weight"])
            frames[n] = data["pixels"] * 64  # density per square degree

    assert frames[1][..., 1].min() == 0
    np.testing.assert_allclose(frames[8], frames[16], atol=1e-12)
    np.testing.assert_allclose(frames[8][1:-1, 1:-1, 1], 1)
    # Bilinear ray deposition integrates to 1/8 on the dark side adjacent to a step.
    np.testing.assert_allclose(frames[8][3, 6:10, 2], [0, 0.125, 0.875, 1], atol=1e-12)
    np.testing.assert_allclose(frames[8][2:6, 8, 0], [0, 0.125, 0.875, 1], atol=1e-12)


@requires_image
def test_input_rejects_a_lossy_16_bit_or_transparency_conversion(tmp_path):
    from PIL import Image

    png = tmp_path / "unsupported.png"
    for raster in (Image.new("I;16", (1, 1), 16000), Image.new("RGBA", (1, 1), (1, 2, 3, 4))):
        raster.save(png)
        with pytest.raises(WorkflowError, match="(?:at most 8 bits|opaque)") as caught:
            image._read_png(png.read_bytes(), Image)
        assert caught.value.code == "IMAGE_UNSUPPORTED"


@requires_image
def test_saved_three_line_project_writes_linear_image(tmp_path, monkeypatch, capsys):
    import numpy as np
    from PIL import Image

    from os_optics_kit._engine import DependencyError, engine_version
    from tests.workflow_fixtures import lens, plane, source

    if engine_version() is None:
        pytest.skip("needs the selected Engine")
    run = tmp_path / "run"
    output = tmp_path / "result"
    chart = tmp_path / "chart.png"
    argv = arguments(chart, run, output)
    try:
        image._engine_api()
    except (DependencyError, WorkflowError) as exc:
        assert exc.code in {"ENGINE_UNSUPPORTED", "ENGINE_FEATURE_UNAVAILABLE"}
        pytest.skip(f"saved-run rendering needs a compatible Engine ({exc.code})")

    from os_optics.local import json_api

    monkeypatch.setenv("OPENSCI_CATALOG_CHECK_INTERVAL", "0")
    emitter = source()
    model = emitter["source_model"]
    del model["power_w"], model["wavelength_nm"]
    model["spectral_lines"] = [{"wavelength_nm": wavelength, "power_w": 0.001} for wavelength in [450, 550, 650]]
    project = {
        "schema": "opensci.project", "project_schema_version": "2.0", "components": [emitter],
        "observations": [plane("P", 40)], "targets": [], "materials": [],
    }
    project = lens(project, "LENS", 40, 0)
    result = json_api.run_project(project, output_dir=str(run), ray_data="summary")
    assert result["ok"], result.get("error")
    Image.new("RGB", (2, 1), (255, 128, 64)).save(chart)
    argv[argv.index("0.02")] = "1"
    argv += ["--field-grid-x", "2", "--field-grid-y", "2", "--launch-grid", "12"]
    status = cli.main(argv)
    response = capsys.readouterr()
    assert status == 0, response.err
    with np.load(output / image.LINEAR_FILE, allow_pickle=False) as arrays:
        assert arrays["pixels"].shape == (1, 2, 3)
        np.testing.assert_array_equal(arrays["wavelengths_nm"], [650, 550, 450])
        np.testing.assert_allclose(arrays["launched_weight"], [2.0, 0.4317210002277985, 0.10253891674808648])
        assert np.all(arrays["inside_weight"] > 0)
        np.testing.assert_allclose(arrays["pixels"].sum(axis=(0, 1)), arrays["inside_weight"])
        np.testing.assert_allclose(arrays["inside_weight"] + arrays["outside_weight"], arrays["transmitted_weight"])
