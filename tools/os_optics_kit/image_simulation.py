"""Render a PNG through the Engine's field-dependent geometric PSFs and write a linear image and a preview."""

from __future__ import annotations

import io
import math
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any

from . import _output, _tempdir
from . import workflow_common as wc
from ._engine import require_engine
from ._version import __version__
from .mtf import resolve_run

if TYPE_CHECKING:
    import numpy as np

SCHEMA = "os-optics-kit.image-simulation"
LINEAR_FILE = "image-linear.npz"
PREVIEW_FILE = "preview.png"
MANIFEST_FILE = "image-simulation.json"
OUTPUT_FILES = (LINEAR_FILE, PREVIEW_FILE, MANIFEST_FILE)
WEIGHT_KEYS = ("launched_weight", "transmitted_weight", "inside_weight", "outside_weight")
CHANNELS = ("R", "G", "B")
# Bound opt-in expansion (192 MiB of float64 RGB before Engine work arrays).
MAX_REFINED_SAMPLES = 8_388_608


def _engine_api():
    installed = require_engine()
    try:
        from os_optics.results.geometric_psf import trace_geometric_psf_grid
        from os_optics.results.geometric_scene import render_geometric_image
    except ImportError as exc:
        if exc.name not in {"os_optics.results.geometric_psf", "os_optics.results.geometric_scene"}:
            raise
        raise wc.WorkflowError(
            "ENGINE_FEATURE_UNAVAILABLE",
            "Image Simulation requires an os-optics build with geometric PSF tracing and image rendering",
            installed=installed,
        ) from None
    from os_optics.results import load_run

    return load_run, trace_geometric_psf_grid, render_geometric_image


def _pillow():
    try:
        from PIL import Image
    except ImportError:
        raise wc.WorkflowError(
            "IMAGE_EXTRA_MISSING", 'install the PNG reader and writer with python -m pip install "os-optics-kit[image]"'
        ) from None
    return Image


def _read_png(data: bytes, image_module: Any) -> tuple[np.ndarray, list[str]]:
    import numpy as np

    try:
        with image_module.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or getattr(image, "n_frames", 1) != 1:
                raise wc.WorkflowError("IMAGE_UNSUPPORTED", "use a single-frame PNG")
            # The first byte of IHDR after width and height is the sample bit depth. Pillow decodes
            # 16-bit truecolor PNG to RGB8, so refuse that input before the conversion loses precision.
            if len(data) <= 24:
                raise wc.WorkflowError("IMAGE_UNREADABLE", "the PNG header is incomplete")
            if data[24] > 8:
                raise wc.WorkflowError("IMAGE_UNSUPPORTED", "use a PNG with at most 8 bits per channel")
            if "A" in image.getbands() or "transparency" in image.info:
                if image.convert("RGBA").getchannel("A").getextrema()[0] < 255:
                    raise wc.WorkflowError("IMAGE_UNSUPPORTED", "use an opaque PNG")
            metadata = sorted(image.info.keys() & {"icc_profile", "srgb", "gamma", "chromaticity"})
            srgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    except (OSError, ValueError, image_module.DecompressionBombError) as exc:
        raise wc.WorkflowError("IMAGE_UNREADABLE", f"cannot read the input PNG: {exc}") from None

    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4), metadata


def _write_preview(image_module: Any, path: Path, linear_rgb: np.ndarray, gain: float) -> None:
    import numpy as np

    # Clamp against the input level for white before applying the gain, avoiding overflow on bright inputs.
    displayed = np.clip(linear_rgb, 0.0, 1.0 / gain) * gain if gain >= 1.0 else np.clip(linear_rgb * gain, 0.0, 1.0)
    srgb = np.where(displayed <= 0.0031308, 12.92 * displayed, 1.055 * displayed ** (1 / 2.4) - 0.055)
    image_module.fromarray(np.rint(srgb * 255).astype(np.uint8)).save(path, format="PNG")


def _sample_density(rgb: np.ndarray, order: list[int], n: int) -> np.ndarray:
    """Repeat linear densities. The Engine applies the smaller angular area at each new midpoint."""
    import numpy as np

    if n == 1:
        return rgb[..., order]
    h, w, bands = rgb.shape
    # Broadcast straight into one allocation, without a partially expanded raster.
    samples = np.empty((h, n, w, n, bands), dtype=rgb.dtype)
    samples[...] = rgb[..., order][:, None, :, None, :]
    return samples.reshape(h * n, w * n, bands)


def _source_sampling(grid: Any, shape: tuple[int, int], n: int, pitch: float) -> tuple[dict, dict]:
    """Estimate step lengths in the Engine's bilinear chief map, independent of detector cropping."""
    import numpy as np

    rows, cols = shape
    ny, nx = len(grid.field_y_deg), len(grid.field_x_deg)
    chiefs = np.asarray([cell.chief_uv_mm for cell in grid.cells]).reshape(ny, nx, -1, 2)

    # The uniform field grid spans the PNG. Use both detector coordinates even for rotated images.
    def step(axis: int, intervals: int, count: int) -> float | None:
        with np.errstate(over="ignore"):
            delta = np.diff(chiefs, axis=axis)
            value = float(np.hypot(delta[..., 0], delta[..., 1]).max()) * (intervals / count) / pitch
        return value if math.isfinite(value) else None

    steps = [step(1, nx - 1, cols), step(0, ny - 1, rows)]
    coarse = any(value is not None and value > 1 for value in steps)
    sampling = {
        "model": "pixel_midpoint" if n == 1 else "constant_density_subcell_midpoints",
        "subdivisions_per_axis": n,
        "shape_yx": [rows, cols],
        "estimated_max_chief_step_xy_detector_pixels": steps,
        "convergence_checked": False,
    }
    placement = ("Each PNG pixel's weight is concentrated at its center." if n == 1 else
                 f"Each PNG pixel's weight is split among {n} x {n} subcell centers.")
    scale = " Estimated projected spacing exceeds one detector pitch." if coarse else ""
    warning = {
        "code": "SOURCE_GRID_COARSE" if coarse else "SOURCE_GRID_UNVERIFIED",
        "message": f"{placement}{scale} Source convergence is unchecked. Extended scenes can show false "
                   "ripple even with correct energy. Double --source-subdivisions at fixed field extent "
                   "and compare linear pixels and energy against your tolerance. Keep 1 for point samples.",
    }
    return sampling, warning


def simulate(
    run: str | Path,
    image: str | Path,
    out: str | Path,
    *,
    monitor: str,
    source: str,
    rgb_wavelengths_nm: tuple[float, float, float],
    field_extent_deg: tuple[float, float],
    detector_shape: tuple[int, int],
    pixel_pitch_mm: float,
    center_uv_mm: tuple[float, float] = (0.0, 0.0),
    field_grid_shape: tuple[int, int] = (5, 5),
    source_subdivisions: int = 1,
    launch_grid: int = 64,
    launch_radius_beam_radii: float | None = None,
    weighting: str = "transmitted",
    exposure: float = 1.0,
    configuration: str | None = None,
    overwrite: bool = False,
) -> dict:
    """Render an angular density with source_subdivisions midpoint samples per pixel axis.

    Shapes are (rows, columns). Exposure affects the PNG only. A single sample retains point inputs.
    """
    width_deg, height_deg = field_extent_deg
    ny, nx = field_grid_shape
    height, width = detector_shape
    if isinstance(source_subdivisions, bool) or not isinstance(source_subdivisions, int) or source_subdivisions < 1:
        raise wc.WorkflowError("BAD_ARGUMENT", "source subdivisions must be a positive integer")
    if not all(math.isfinite(value) and 0 < value < 180 for value in field_extent_deg):
        raise wc.WorkflowError("BAD_ARGUMENT", "field width and height must be in (0, 180) degrees")
    if min(height, width) < 1 or min(ny, nx) < 2:
        raise wc.WorkflowError("BAD_ARGUMENT", "detector dimensions must be positive and sampling counts at least 2")
    if not 4 <= launch_grid <= 512:
        raise wc.WorkflowError("BAD_ARGUMENT", "launch grid size must be from 4 through 512")
    if not all(math.isfinite(value) for value in (*center_uv_mm, pixel_pitch_mm, exposure)):
        raise wc.WorkflowError("BAD_ARGUMENT", "detector center, pitch and exposure must be finite")
    if pixel_pitch_mm <= 0 or exposure <= 0:
        raise wc.WorkflowError("BAD_ARGUMENT", "pixel pitch and exposure must be positive")
    if launch_radius_beam_radii is not None and (
        not math.isfinite(launch_radius_beam_radii) or launch_radius_beam_radii <= 0
    ):
        raise wc.WorkflowError("BAD_ARGUMENT", "launch radius must be finite and positive")
    if len(set(rgb_wavelengths_nm)) != 3 or not all(math.isfinite(w) and w > 0 for w in rgb_wavelengths_nm):
        raise wc.WorkflowError("BAD_ARGUMENT", "supply three distinct positive finite R, G and B wavelengths in nm")
    if weighting not in {"transmitted", "uniform"}:
        raise wc.WorkflowError("BAD_ARGUMENT", "weighting must be transmitted or uniform")
    field_area_deg2 = width_deg * height_deg
    if field_area_deg2 == 0:
        raise wc.WorkflowError("BAD_ARGUMENT", "field area is too small to represent")
    gain = (height * width / field_area_deg2) * exposure
    if not math.isfinite(gain) or gain <= 0:
        raise wc.WorkflowError("BAD_ARGUMENT", "preview gain must be positive and finite")

    load_run, trace, render = _engine_api()
    image_module = _pillow()
    import numpy as np

    image_path = Path(image)
    run_dir = resolve_run(run, configuration)
    out_dir = wc.check_output(out, overwrite, OUTPUT_FILES, keep=(image_path, run_dir))
    try:
        data = image_path.read_bytes()
    except OSError as exc:
        raise wc.WorkflowError("IMAGE_UNREADABLE", f"cannot read {image_path}: {exc}") from None
    linear_rgb, color_metadata = _read_png(data, image_module)
    sample_count = math.prod(linear_rgb.shape[:2]) * source_subdivisions**2
    if source_subdivisions > 1 and sample_count > MAX_REFINED_SAMPLES:
        raise wc.WorkflowError(
            "BUDGET_EXCEEDED", f"refined source grid exceeds {MAX_REFINED_SAMPLES} samples. "
            "Reduce --source-subdivisions or use 1 for the original grid. Convergence remains unchecked.",
        )
    results = load_run(run_dir, verify=True)
    identity = results.identity()
    grid = trace(
        results, monitor, source_id=source,
        field_x_deg=np.linspace(-width_deg / 2, width_deg / 2, nx),
        field_y_deg=np.linspace(-height_deg / 2, height_deg / 2, ny),
        launch_grid=launch_grid, launch_radius_beam_radii=launch_radius_beam_radii,
        wavelengths_nm=rgb_wavelengths_nm, weighting=weighting,
    )
    wavelengths = [float(value) for value in grid.wavelengths_nm]
    source_order = [rgb_wavelengths_nm.index(wavelength) for wavelength in wavelengths]
    preview_order = [wavelengths.index(wavelength) for wavelength in rgb_wavelengths_nm]
    scene = _sample_density(linear_rgb, source_order, source_subdivisions)
    sampling, warning = _source_sampling(grid, scene.shape[:2], source_subdivisions, pixel_pitch_mm)
    rendered = render(
        grid, scene, field_extent_deg=field_extent_deg, detector_shape=detector_shape,
        pixel_pitch_mm=pixel_pitch_mm, center_uv_mm=center_uv_mm,
    )
    del scene
    ledger = {key: getattr(rendered, key) for key in WEIGHT_KEYS}
    energy = [
        {"wavelength_nm": wavelength, **{key: float(value[index]) for key, value in ledger.items()}}
        for index, wavelength in enumerate(wavelengths)
    ]
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": 1,
        "kit_version": __version__,
        "engine": wc.engine_identity(),
        "status": "COMPLETED",
        "model": "direct_geometric",
        "source_sampling": sampling,
        "warnings": [warning],
        "run": {"directory": run_dir.as_posix(), "configuration_id": configuration, "identity": identity},
        "input": {
            "path": image_path.as_posix(), "sha256": wc.sha256_bytes(data),
            "shape_yx": list(linear_rgb.shape[:2]), "color_encoding": "sRGB",
            "rgb_wavelengths_nm": dict(zip(CHANNELS, rgb_wavelengths_nm)),
            "color_interpretation": "PNG samples interpreted as sRGB independently of embedded color metadata",
            "embedded_color_metadata": color_metadata,
            "quantity": "relative linear scene weight per square degree",
        },
        "geometry": {
            "source_id": source, "monitor_id": monitor,
            "field_extent_xy_deg": list(field_extent_deg), "field_center_xy_deg": [0.0, 0.0],
            "field_x_deg": [float(value) for value in grid.field_x_deg],
            "field_y_deg": [float(value) for value in grid.field_y_deg],
            "launch_grid": launch_grid, "requested_launch_radius_beam_radii": launch_radius_beam_radii,
            "launch_radius_beam_radii": grid.launch_radius_beam_radii, "pupil_basis": grid.pupil_basis,
            "weighting": weighting,
            "detector_shape_vu": list(detector_shape), "pixel_pitch_mm": pixel_pitch_mm,
            "detector_center_uv_mm": list(center_uv_mm),
            "array_axes": {
                "source": ["descending field y", "ascending field x", "wavelength"],
                "detector": ["descending monitor v", "ascending monitor u", "wavelength"],
            },
        },
        "linear_image": {
            "file": LINEAR_FILE, "pixel_array": "pixels", "wavelengths_nm": wavelengths,
            "quantity": "relative scene weight integrated over a detector pixel",
        },
        "energy": {
            "quantity": "relative scene weight integrated across the angular image",
            "per_wavelength": energy,
        },
        "preview": {"file": PREVIEW_FILE, "color_encoding": "sRGB", "exposure": exposure, "linear_gain": gain},
    }
    # Finish the files before replacing the previous result. Publish the manifest after the arrays and preview.
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with _tempdir.TemporaryDirectory(prefix=".image-simulation-", dir=out_dir.parent) as staging:
        temporary = Path(staging)
        np.savez_compressed(temporary / LINEAR_FILE, pixels=rendered.pixels, wavelengths_nm=wavelengths, **ledger)
        _write_preview(image_module, temporary / PREVIEW_FILE, rendered.pixels[..., preview_order], gain)
        for artifact in ("linear_image", "preview"):
            manifest[artifact]["sha256"] = wc.sha256_file(temporary / manifest[artifact]["file"])
        wc.write_json(temporary / MANIFEST_FILE, manifest)
        wc.prepare_output(out_dir, overwrite, OUTPUT_FILES, keep=(image_path, run_dir))
        for filename in OUTPUT_FILES:
            (temporary / filename).replace(out_dir / filename)
    return {
        "status": "COMPLETED",
        "source_sampling": sampling,
        "warnings": [warning],
        "out": out_dir.as_posix(),
        "manifest": (out_dir / MANIFEST_FILE).as_posix(),
        "linear_image": (out_dir / LINEAR_FILE).as_posix(),
        "preview": (out_dir / PREVIEW_FILE).as_posix(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = wc.ArgumentParser(prog="os-optics-kit image", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("simulate", help="simulate an angular PNG at an image-plane monitor")
    command.add_argument("run", type=Path, help="saved Engine run directory")
    command.add_argument("input", type=Path, help="opaque PNG with sRGB samples")
    command.add_argument("--monitor", required=True, help="observation plane ID")
    command.add_argument("--source", required=True, help="source ID used to trace the pupil")
    command.add_argument("--configuration", help="configuration ID of a multi-configuration run")
    command.add_argument("--rgb-wavelengths-nm", nargs=3, required=True, type=float, metavar=("R", "G", "B"),
                         help="three configured spectral lines, specified in PNG's R, G, B order")
    command.add_argument("--field-width-deg", type=float, required=True, help="scene width centered at 0 degrees")
    command.add_argument("--field-height-deg", type=float, required=True, help="scene height centered at 0 degrees")
    command.add_argument("--source-subdivisions", type=int, default=1, metavar="N",
                         help="N x N midpoint samples per PNG pixel at fixed density (default 1, pixel center). "
                              "Double N to check extended scenes for false ripple. "
                              f"For N > 1 the refined grid is limited to {MAX_REFINED_SAMPLES} samples.")
    command.add_argument("--field-grid-x", type=int, default=5, help="PSF grid size along x (default: 5)")
    command.add_argument("--field-grid-y", type=int, default=5, help="PSF grid size along y (default: 5)")
    command.add_argument("--launch-grid", type=int, default=64, help="pupil samples per axis (4 through 512, default: 64)")
    command.add_argument("--launch-radius-beam-radii", type=float, help="explicit launch radius in beam radii")
    command.add_argument("--weighting", choices=("transmitted", "uniform"), default="transmitted",
                         help="pupil-ray weighting (default: transmitted)")
    command.add_argument("--width", type=int, required=True, help="number of detector columns")
    command.add_argument("--height", type=int, required=True, help="number of detector rows")
    command.add_argument("--pixel-pitch-mm", type=float, required=True, help="square detector-pixel pitch in mm")
    command.add_argument("--center-u-mm", type=float, default=0.0, help="detector center along monitor u (default: 0)")
    command.add_argument("--center-v-mm", type=float, default=0.0, help="detector center along monitor v (default: 0)")
    command.add_argument("--exposure", type=float, default=1.0, help="relative gain for the PNG preview (default: 1)")
    command.add_argument("--out", type=Path, required=True, help="output directory (new or empty)")
    command.add_argument("--overwrite", action="store_true", help="replace this command's files in a non-empty --out")

    def workflow():
        try:
            args = parser.parse_args(argv)
        except ValueError as exc:
            raise wc.WorkflowError("BAD_ARGUMENT", str(exc)) from None
        red, green, blue = args.rgb_wavelengths_nm
        summary = simulate(
            args.run, args.input, args.out, monitor=args.monitor, source=args.source,
            rgb_wavelengths_nm=(red, green, blue),
            field_extent_deg=(args.field_width_deg, args.field_height_deg), detector_shape=(args.height, args.width),
            pixel_pitch_mm=args.pixel_pitch_mm, center_uv_mm=(args.center_u_mm, args.center_v_mm),
            field_grid_shape=(args.field_grid_y, args.field_grid_x), launch_grid=args.launch_grid,
            source_subdivisions=args.source_subdivisions,
            launch_radius_beam_radii=args.launch_radius_beam_radii, weighting=args.weighting, exposure=args.exposure,
            configuration=args.configuration, overwrite=args.overwrite,
        )
        for warning in summary["warnings"]:
            _output.print_json({"warning": warning}, sys.stderr)
        return summary

    return wc.emit(lambda: wc.refuse_denied_output(workflow), {"COMPLETED": 0})
