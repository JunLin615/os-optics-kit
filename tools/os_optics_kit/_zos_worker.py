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
    connection = bridge["connection"]()
    app = connection.CreateNewApplication()
    if app is None:
        raise RuntimeError("standalone connection unavailable")
    mode = str(app.Mode)
    if mode.lower() not in {"server", "standalone"}:
        # Never close or operate on a connection reporting an interactive mode.
        _save("probe.json", {"mode": mode})
        raise RuntimeError("expected a standalone instance")
    try:
        probe = dict(mode=mode, version=str(app.OpticStudioVersion), licensed=app.IsValidLicenseForAPI is True)
        _save("probe.json", probe)
        if not probe["licensed"]:
            raise RuntimeError(f"license unavailable: {getattr(app, 'InitializationErrors', '')}")
        if not probe["version"].strip() or probe["version"] == "None":
            raise RuntimeError("missing OpticStudio version")
        if request.get("probe_only"):
            return
        if probe["version"] != request["version"]:
            raise RuntimeError("unexpected OpticStudio version")
        system = app.PrimarySystem
        model = Path(request["model"]).resolve()
        loaded = system.LoadFile(str(model), False)
        message = (system.GetCurrentStatus() or "").strip()
        if loaded is not True or message:
            raise RuntimeError(f"optical system refused the model: {message or 'LoadFile returned false'}")
        if not system.SystemFile or not model.samefile(system.SystemFile):
            raise RuntimeError("system file differs from the staged model")
        result = bridge["measure"](system, request["settings"])
        _save("readback.json", result)
        if not system.SystemFile or not model.samefile(system.SystemFile):
            raise RuntimeError("system file changed during measurement")
        if not isinstance(result, dict) or not isinstance(result.get("settings"), dict) or not result.get("values"):
            raise ValueError("bridge did not return settings and measurements")
        if message := (system.GetCurrentStatus() or "").strip():
            raise RuntimeError(f"optical system reported an analysis error: {message}")
    finally:
        app.CloseApplication()


if __name__ == "__main__":
    _run()
