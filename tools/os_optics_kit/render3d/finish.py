"""Verify Studio display settings and optionally smooth a separate display copy."""

from __future__ import annotations

from pathlib import Path

import numpy as np


def verify(frame: dict, preset: str, method: str) -> None:
    """Confirm Studio actually delivered the requested lighting and native display treatment."""
    plan = frame.get("studio_plan")
    settings = frame.get("settings")
    if (not isinstance(plan, dict) or not isinstance(settings, dict) or settings.get("preset") != preset
            or "backend" not in frame or "fallback" not in frame):
        raise ValueError("OS Render did not confirm the requested Studio plan and lighting preset")
    native = plan.get("denoiser")
    if method == "optix":
        if frame["backend"] != "cuda-studio" or frame["fallback"] or native != "optix":
            raise ValueError(f"OS Render did not confirm native OptiX on CUDA Studio "
                             f"(backend={frame['backend']}, fallback={frame['fallback']}, denoiser={native})")
    elif native:
        raise ValueError(f"OS Render applied an unexpected native denoiser: {native}")


def _smooth(rgb):
    # Estimate local signal from a lightly blurred guide. In uniform areas use
    # the wider mean. Near sharp edges prefer the guide, independently of hue.
    from scipy.ndimage import gaussian_filter, median_filter

    # Isolated bright samples on polished edges bias even a wide local mean.
    median = median_filter(rgb, (3, 3, 1))
    rgb = median + np.clip(rgb - median, -20, 20)
    guide = gaussian_filter(rgb, (0.78, 0.78, 0))
    mean = gaussian_filter(guide, (2.0, 2.0, 0))
    noise = np.mean((rgb - guide) ** 2, axis=2)
    edge = np.mean((guide - mean) ** 2, axis=2)
    ratio = gaussian_filter(edge, 1) / (gaussian_filter(noise, 2) + 12)
    weight = np.clip((ratio - .32) * 1.2, 0, 1)[:, :, None]
    return mean + weight * (guide - mean)


def product(output: Path) -> str:
    """Write a smoothed still, retaining the raw sRGB Studio frame for comparison."""
    from os_optics.viewer.png import png_bytes

    source = np.load(output / "frame" / "rgb.npy", mmap_mode="r", allow_pickle=False)
    result = np.empty_like(source, subok=False)
    for y in range(0, len(source), 256):
        start = max(0, y - 16)
        tile = source[start:y + 272].astype(np.float32)
        result[y:y + 256] = np.rint(_smooth(tile)[y - start:y - start + 256])
    (output / "product.png").write_bytes(png_bytes(result))
    return "product.png"
