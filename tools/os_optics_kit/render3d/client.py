"""One-shot requests to a separately installed, trusted local OS Render CLI."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import threading

from .._winjob import kill_with_this_process

_REQUEST_BYTES = 256 * 1024**2
_REPLY_BYTES = 8 * 1024**2
_TIMEOUT = 3600
PRESETS = ("precision", "product", "science")
DENOISERS = ("kit", "none", "optix")


def _command(renderer: str | Path) -> list[str]:
    # Resolve before changing directory. Preserve venv interpreter symlinks.
    program = shutil.which(str(renderer))
    if not program:
        raise ValueError("OS Render unavailable. Install it separately or pass its executable with --renderer.")
    path = Path(program).absolute()
    if path.name.lower() == "os-render.cmd":
        # Windows portable bundle. Avoid a command shell, including for paths with metacharacters.
        path = path.with_name("python.exe")
    if path.suffix.lower() in (".bat", ".cmd"):
        raise ValueError("Use the OS Render executable or its Python interpreter instead of a batch script.")
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", path.name, re.IGNORECASE):
        return [str(path), "-I", "-B", "-X", "utf8", "-m", "os_render"]
    return [str(path)]


def _save(output: Path, request: dict) -> str:
    op = request.get("op")
    if op not in ("render", "paths", "pick", "compare", "project"):
        raise ValueError("Unsupported OS Render operation")
    payload = json.dumps(request, allow_nan=False, separators=(",", ":"))
    if len(payload) > _REQUEST_BYTES:
        raise ValueError("OS Render request too large. Reduce scene detail or the number of visible objects.")
    for i in range(256):
        name = f"request-{op}.json" if not i else f"request-{op}-{i}.json"
        try:
            with (output / name).open("x", encoding="ascii") as stream:
                stream.write(payload)
            return name
        except FileExistsError:
            continue
    raise ValueError(f"Too many OS Render {op} requests in this directory")


def _run(command: list[str], output: Path) -> tuple[bytes, int]:
    # Bound the pipe read as well as the process lifetime, including Windows console launchers.
    with subprocess.Popen(command, cwd=output, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout is not None
        job = kill_with_this_process(proc)

        def stop():
            if job is not None:
                job.close()
            proc.kill()

        timer = threading.Timer(_TIMEOUT + 30, stop)
        timer.start()
        try:
            data = proc.stdout.read(_REPLY_BYTES + 1)
            if len(data) > _REPLY_BYTES:
                raise ValueError("OS Render reply exceeded the size limit")
            code = proc.wait()
            if not timer.is_alive():
                raise ValueError("OS Render timed out. Reduce resolution or sample count.")
            return data, code
        finally:
            timer.cancel()
            timer.join()
            stop()


def invoke(renderer: str | Path, output: Path, request: dict) -> dict:
    """Retain a replayable request in the authorized export directory and run it there."""
    command = _command(renderer)
    name = _save(output, request)
    try:
        data, code = _run([*command, name], output)
    except OSError as exc:
        raise ValueError(f"Could not launch OS Render: {exc}") from exc
    try:
        reply = json.loads(data.decode("utf-8"))
        if not isinstance(reply, dict):
            raise ValueError("expected an object")
        json.dumps(reply, allow_nan=False)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid OS Render reply (exit {code}). Check the executable with os-render doctor.") from exc
    if code or reply.get("status") == "error":
        reason = reply.get("message") or reply.get("error") or "request failed"
        detail = f"{reply.get('code', code)}: {reason} {reply.get('action', '')}"
        raise ValueError(f"OS Render {request['op']} {detail[:600].strip()}")
    return reply


def frame_request(objects: list[dict], camera: dict, size: tuple[int, int], *, style: str,
                  clip: list[float] | None, device: str, spp: int, exposure: float,
                  memory_mb: int, vram_mb: int = 2048, preset: str | None = None,
                  denoise: str | None = None) -> dict:
    """Choose full CPU geometry evidence or a Studio still, both in DESIGN millimetres."""
    studio = style == "product"
    if style not in ("engineering", "section", "product") or (style == "section") != (clip is not None):
        raise ValueError("Expected engineering, section with a clip plane, or product")
    if device not in ("cpu", "cuda", "auto"):
        raise ValueError("Expected cpu, cuda or auto")
    if not studio and (preset is not None or denoise is not None):
        raise ValueError("--preset and --denoise require --style product")
    if preset is not None and preset not in PRESETS:
        raise ValueError("choose a Studio preset from " + ", ".join(PRESETS))
    if denoise is not None and denoise not in DENOISERS:
        raise ValueError("choose a display denoiser from " + ", ".join(DENOISERS))
    if denoise == "optix" and device != "cuda":
        raise ValueError("--denoise optix requires explicit --device cuda")
    if not studio and device == "cuda":
        raise ValueError("Full geometry evidence requires CPU. Use --style product for Studio CUDA.")
    if any(type(x) is not int or x < 1 for x in (*size, spp, memory_mb, vram_mb)):
        raise ValueError("Size, samples and memory budgets must be positive integers")
    pixels = size[0] * size[1]
    limit = 16_777_216 if studio else 4_000_000
    if pixels > limit:
        raise ValueError(f"{style} exceeds the OS Render limit of {limit} pixels")
    request = dict(op="render", out="frame", scene={"objects": objects}, camera=camera, size=list(size),
                   exposure=exposure, device=device, memory_mb=memory_mb, vram_mb=vram_mb,
                   timeout=_TIMEOUT, max_pixels=pixels)
    if studio:
        # Allow transmission through stacks of lenses. Keep highlights stable for matched views.
        rig = {k: camera[k] for k in ("eye", "target", "up", "span")}
        request.update(mode="studio", storage="npy", outputs=["rgb"], preset=preset or "precision", studio_rig=rig,
                       spp=spp, max_depth=32, smooth_angle=28, tile_size=512, seed=29)
        if denoise == "optix":
            request["denoise"] = True
    else:
        request.update(mode="outline", storage="npy", layers=16,
                       outputs=["rgb", "object", "triangle", "weights", "world", "normal", "depth", "hits", "visibility"])
        if clip is not None:
            # Optical patches need not be closed solids. Do not manufacture caps.
            request["clip"] = clip
    return request
