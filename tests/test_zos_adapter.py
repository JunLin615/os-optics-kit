"""The documented adapter runs in the real isolated worker, using only local synthetic types."""

import json
from pathlib import Path

import pytest

from os_optics_kit import workflow_common as wc, zos, zos_jobs

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "examples" / "zos" / "standalone_reli.py"

# Provide the subset of the .NET API used by the example before importing it.
# No solver, assemblies, runtime or third-party package is loaded by this test.
STUB = """
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace as NS

def event(message):
    with open("events.log", "a") as handle:
        print(message, file=handle)

class Fields:
    NumberOfFields = 3
    def GetFieldType(self):
        return "Angle"
    def GetField(self, position):
        assert position == 3
        return NS(FieldNumber=3, IsActive=True, X=0.0, Y=15.0)

class Waves:
    NumberOfWavelengths = 2
    def GetWavelength(self, position):
        assert position == 2
        return NS(WavelengthNumber=2, IsActive=True, Wavelength=0.55)

class MeritEditor:
    def GetOperandValue(self, operand, srf, wave, hx, hy, px, py, ex, ey):
        assert (operand, srf, wave, hx, hy, px, py, ex, ey) == ("RELI", 60, 2, 3., 0., 0., 0., 0., 0.)
        event("RELI")
        return .625

class System:
    Mode = "Sequential"
    SystemData = NS(Wavelengths=Waves(), Fields=Fields())
    MFE = MeritEditor()
    def LoadFile(self, lensFile, saveIfNeeded):
        assert not saveIfNeeded and Path(lensFile).parent == Path.cwd()
        event("load")
        kind = Path(lensFile).read_bytes()
        self.SystemFile = "adapter.py" if kind == b"wrong" else lensFile
        return kind != b"refused"
    def GetCurrentStatus(self):
        return ""

class Application:
    Mode = "Server"
    OpticStudioVersion = 123456
    IsValidLicenseForAPI = Path.cwd().name != "denied"
    InitializationErrors = "license not available"
    PrimarySystem = System()
    def CloseApplication(self):
        event("closed")

class Connection:
    def CreateNewApplication(self):
        event("standalone")
        return Application()

sys.platform = "win32"
sys.modules["pythonnet"] = NS(load=event)
sys.modules["clr"] = NS(AddReference=lambda path: event(Path(path).name))
sys.modules["ZOSAPI"] = NS(ZOSAPI_Connection=Connection, SystemType=NS(Sequential="Sequential"))
sys.modules["ZOSAPI.SystemData"] = NS(FieldType=NS(Angle="Angle"))
sys.modules["ZOSAPI.Editors.MFE"] = NS(MeritOperandType=NS(RELI="RELI"))
"""


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setattr(zos_jobs, "_lock_path", lambda: tmp_path / "lock")
    monkeypatch.setenv("OS_OPTICS_ZOS_DIR", str(tmp_path))
    for filename in ("ZOSAPI_Interfaces.dll", "ZOSAPI.dll"):
        (tmp_path / filename).touch()
    (tmp_path / "lens.zmx").write_bytes(b"local model")
    adapter = tmp_path / "stub.py"
    adapter.write_text(STUB + f"globals().update(runpy.run_path({str(EXAMPLE)!r}))\n", encoding="utf-8")
    return ["--bridge", str(adapter)]


def settings():
    return dict(wave_index=2, wavelength_nm=550.0, field_index=3, field_xy_deg=[0.0, 15.0], sampling_requested=60)


def job(root, version, configuration):
    return str(wc.write_json(root / "job.json", dict(code="sample", version=version,
                                                      model="lens.zmx", settings=configuration)))


def test_probe_then_measure_a_single_wave(tmp_path, demo, capsys):
    probe = tmp_path / "probe"
    assert zos.main(["probe", *demo, "--out", str(probe)]) == 0
    detected = json.loads(capsys.readouterr().out)["probe"]
    assert detected == {"licensed": True, "version": "123456", "mode": "Server"}
    startup = ["netfx", "ZOSAPI_Interfaces.dll", "ZOSAPI.dll", "standalone"]
    assert (probe / "events.log").read_text().splitlines() == [*startup, "closed"]
    assert not (probe / "model.zmx").exists()
    out = tmp_path / "run"
    assert zos.main(["run", job(tmp_path, detected["version"], settings()), *demo, "--out", str(out)]) == 0
    assert (out / "events.log").read_text().splitlines() == [*startup, "load", "RELI", "closed"]
    result = wc.read_json(out / "readback.json")
    assert result["settings"] == settings()
    assert result["values"] == {"RELI": .625, "unit": "1", "sampling_actual": None, "zero_reported": False}
    assert (tmp_path / "lens.zmx").read_bytes() == b"local model"


@pytest.mark.parametrize("condition", ["denied", "refused", "wrong", "off-wave", "zero-index"])
def test_example_fails_closed_and_retains_the_attempt(tmp_path, demo, condition):
    out = tmp_path / condition
    (tmp_path / "lens.zmx").write_bytes(condition.encode())
    config = settings()
    if condition == "off-wave":
        config["wavelength_nm"] = 610.0
    if condition == "zero-index":
        config["wave_index"] = 0
    assert zos.main(["run", job(tmp_path, "123456", config), *demo, "--out", str(out)]) == 4
    events = (out / "events.log").read_text().splitlines()
    assert events[-1] == "closed" and "RELI" not in events
    assert wc.read_json(out / "sample.run.json")["exit"] != 0
    if condition == "denied":
        assert not wc.read_json(out / "probe.json")["licensed"]
        assert "load" not in events and "license not available" in (out / "worker.log").read_text()
    if condition == "off-wave":
        actual = wc.read_json(out / "readback.json")
        assert actual["settings"]["wavelength_nm"] == 550 and actual["values"]["RELI"] is None
