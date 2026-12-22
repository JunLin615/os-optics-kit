"""Private child entry point. No adapter is loaded by an archive reader."""

from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys


def _save(filename, value):
    with open(filename, "x", encoding="utf-8") as handle:
        json.dump(value, handle, allow_nan=False, indent=1)


def _run():
    raw = Path("request.json").read_bytes()
    if len(sys.argv) != 2 or sha256(raw).hexdigest() != sys.argv[1]:
        raise ValueError("staged request changed")
    request = json.loads(raw)
    for path, expected in request["files"].items():
        if sha256(Path(path).read_bytes()).hexdigest() != expected:
            raise ValueError("staged job inputs changed")
    bridge = runpy.run_path("adapter.py")
    app = bridge["connection"]().CreateNewApplication()
    if app is None:
        raise RuntimeError("standalone connection unavailable")
    mode = str(app.Mode)
    if mode.lower() not in {"server", "standalone"}:
        # Never close or operate on a connection reporting an interactive mode.
        _save("probe.json", {"mode": mode})
        raise RuntimeError("expected a standalone instance")
    try:
        probe = dict(mode=mode, version=str(app.OpticStudioVersion), licensed=bool(app.IsValidLicenseForAPI))
        _save("probe.json", probe)
        if not probe["licensed"]:
            raise RuntimeError(f"license unavailable: {getattr(app, 'InitializationErrors', '')}")
        if probe["version"] != request["version"]:
            raise RuntimeError("unexpected OpticStudio version")
        system = app.PrimarySystem
        system.LoadFile(str(Path(request["model"]).resolve()), False)
        if message := (system.GetCurrentStatus() or "").strip():
            raise RuntimeError(f"optical system refused the model: {message}")
        result = bridge["measure"](system, request["settings"])
        _save("readback.json", result)
        if not isinstance(result, dict) or not isinstance(result.get("settings"), dict) or not result.get("values"):
            raise ValueError("bridge did not return settings and measurements")
        if message := (system.GetCurrentStatus() or "").strip():
            raise RuntimeError(f"optical system reported an analysis error: {message}")
    finally:
        app.CloseApplication()


if __name__ == "__main__":
    _run()
