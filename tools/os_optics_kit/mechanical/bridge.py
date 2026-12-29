"""Isolate the optional OS Mech CLI and collect its original reports for a single assembly pose."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import threading

from .._tempdir import TemporaryDirectory
from .._winjob import kill_with_this_process

_MAX_BYTES = 64 * 1024 * 1024  # per report, including observation triangles
_REPORTS: dict[str, tuple[str, dict[str | None, int]]] = {
    "assembly": ("assembly-report", {"not_run": 0, "pass": 0, "fail": 1, "unknown": 3}),
    "paths": ("path-report", {"clear": 0, "blocked": 1, "unknown": 3}),
    "gauges": ("gauge-report", {"pass": 0, "fail": 1, "unknown": 3}),
    "observe": ("observation", {None: 0}),
    "pick": ("pick", {"ok": 0, "unknown": 3}),
}


def _command(executable: str | Path) -> list[str]:
    program = shutil.which(str(executable))
    if not program:
        raise ValueError("OS Mech unavailable. Install it separately or specify its executable or Python interpreter.")
    path = Path(program).absolute()  # preserve venv interpreter symlinks
    if path.name.lower() == "os-mech.cmd":
        # Portable Windows distribution. Never send instance names through a command shell.
        path = path.parent / "runtime" / "python.exe"
    if path.suffix.lower() in (".cmd", ".bat"):
        raise ValueError("Use the OS Mech executable or its Python interpreter instead of a batch script.")
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", path.name, re.IGNORECASE):
        return [str(path), "-I", "-B", "-X", "utf8", "-m", "os_mech"]
    return [str(path)]


def _invoke(command: list[str], cwd: Path, action: str, args: list[str], timeout: float) -> tuple[bytes, int]:
    # OS Mech emits one JSON document on stdout, including for input and kernel errors.
    with subprocess.Popen([*command, action, *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout is not None
        job = kill_with_this_process(proc)

        expired = False

        def stop():
            nonlocal expired
            expired = True
            if job is not None:
                job.close()
            proc.kill()

        # Bound the read itself. communicate(timeout=...) would still buffer unlimited output.
        timer = threading.Timer(timeout, stop)
        timer.start()
        try:
            data = proc.stdout.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                raise ValueError(f"OS Mech {action} exceeded the {_MAX_BYTES} byte report limit")
            code = proc.wait()
            if expired:
                raise ValueError(f"OS Mech {action} timed out after {timeout:g} s")
            return data, code
        finally:
            timer.cancel()
            timer.join()
            stop()


def _number(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def _report(command: list[str], cwd: Path, action: str, args: list[str], timeout: float) -> dict:
    try:
        data, code = _invoke(command, cwd, action, args, timeout)
    except OSError as exc:
        raise ValueError(f"Could not run OS Mech {action}: {exc}") from exc
    try:
        doc = json.loads(data.decode("utf-8"), parse_constant=_number, parse_float=_number)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"OS Mech {action} returned invalid JSON (exit {code}). Check its installation.") from exc
    if isinstance(doc, dict) and "error" in doc:
        raise ValueError(f"OS Mech {action} ({doc.get('status')}): {str(doc['error'])[:500]}")
    schema, codes = _REPORTS[action]
    if (not isinstance(doc, dict) or doc.get("schema") != f"os-mech/{schema}/1" or doc.get("units") != "mm"
            or not isinstance(doc.get("status"), (str, type(None))) or codes.get(doc.get("status")) != code):
        raise ValueError(f"Incompatible OS Mech {action} report or exit status ({code})")
    return doc


def _identity(value: dict) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _options(positions, timeout):
    if type(timeout) not in (int, float) or not 0 < timeout <= threading.TIMEOUT_MAX:
        raise ValueError("OS Mech timeout must be a positive finite duration within the platform limit")
    if not isinstance(positions, dict):
        raise ValueError("positions must map joint names to numbers")
    pose = []
    for name, value in positions.items():
        if not isinstance(name, str) or type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("positions must map joint names to finite numbers")
        pose.append(f"--position={name}={value}")
    return pose


def pick(assembly: dict, observation: dict, selection: dict, *, mech: str | Path = "os-mech",
         timeout: float = 120) -> dict:
    """Rebuild this observed pose in OS Mech and project the display pick onto the original CAD face."""
    from .._path_records import index, text, vector

    instance = text(selection.get("instance"), "instance")
    triangle = index(selection.get("triangle"))
    weights = vector(selection.get("weights"))
    if (not selection.get("observation_id") or selection["observation_id"] != observation.get("observation_id")
            or observation.get("subject") != "assembly"):
        raise ValueError("pick requires the matching assembly observation")
    pose = _options(observation.get("positions"), timeout)
    command = _command(mech)
    with TemporaryDirectory(prefix="os-optics-pick-") as tmp:
        root = Path(tmp)
        for name, data in (("assembly", assembly), ("observation", observation)):
            (root / f"{name}.json").write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
        args = ["assembly.json", "observation.json", f"--instance={instance}", "--triangle", str(triangle),
                "--weights", *map(str, weights), *pose]
        result = _report(command, root, "pick", args, timeout)
    if any(result.get(k) != selection[k] for k in ("instance", "triangle", "observation_id")):
        raise ValueError("OS Mech pick does not match the selected triangle")
    return result


def measure(assembly: dict, packet: dict, roles: dict, *, positions: dict | None = None,
            requirements: dict | None = None, observe: bool = False, gauges: dict | None = None,
            executable: str | Path = "os-mech", timeout: float = 120) -> dict:
    """Run trusted OS Mech with native JSON inputs. Timeout is in seconds per operation.

    Supply the full assembly requirements and/or gauges documents to check fit. Select observe only
    when authorized to retain the mesh. Blocked paths, failed checks and unresolved measurements
    remain in the original reports. Missing or inconsistent evidence raises ValueError.
    """
    if not isinstance(observe, bool):
        raise ValueError("observe must be boolean")
    if positions is None:
        positions = {}
    pose = _options(positions, timeout)
    command = _command(executable)
    with TemporaryDirectory(prefix="os-optics-mech-") as tmp:
        root = Path(tmp)
        for name, doc in (("assembly", assembly), ("paths", packet), ("roles", roles),
                          ("requirements", requirements), ("gauges", gauges)):
            if doc is not None:
                (root / f"{name}.json").write_text(json.dumps(doc, allow_nan=False), encoding="utf-8")

        def run(action, *args):
            return _report(command, root, action, ["assembly.json", *args, *pose], timeout)

        fit_args = ["--requirements", "requirements.json"] if requirements is not None else []
        fit = run("assembly", *fit_args)
        paths = run("paths", "paths.json", "--roles", "roles.json")
        reports = {"assembly": fit, "paths": paths}
        if gauges is not None:
            reports["gauges"] = run("gauges", "gauges.json")
        if observe:
            reports["observation"] = run("observe")

    for key in ("assembly_id", "pose_id", "positions", "versions"):
        if fit.get(key) is None or any(doc.get(key) != fit[key] for doc in reports.values()):
            raise ValueError(f"OS Mech reports disagree or are missing {key}")
    if not isinstance(fit["positions"], dict) or any(fit["positions"].get(k) != v for k, v in positions.items()):
        raise ValueError("OS Mech reports do not match the requested positions")
    if paths.get("roles") != roles or paths.get("input_id") != _identity(packet):
        raise ValueError("OS Mech report does not match the requested paths and roles")
    if (not isinstance(paths.get("paths"), list) or not all(isinstance(p, dict) for p in paths["paths"])
            or [p.get("id") for p in paths["paths"]] != packet.get("path_ids")):
        raise ValueError("OS Mech path manifest mismatch")
    return reports
