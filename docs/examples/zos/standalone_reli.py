"""Minimal read-only adapter for 'os-optics-kit zos probe' and 'zos run' on Windows.

The licensed installation and the sequential model stay local. See docs/en/zos.md.
The kit worker owns the standalone application, the lock and cleanup.
"""

import math
import os
from pathlib import Path
import sys


def connection():
    """Bind explicitly to two local .NET Framework assemblies, without searching for installations."""
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise RuntimeError("use 64-bit Python on Windows")
    root = Path(os.environ.get("OS_OPTICS_ZOS_DIR", ""))
    if not root.is_absolute():
        raise ValueError("set OS_OPTICS_ZOS_DIR to the trusted OpticStudio installation directory")
    assemblies = [root / name for name in ("ZOSAPI_Interfaces.dll", "ZOSAPI.dll")]
    for path in assemblies:
        if not path.is_file():
            raise FileNotFoundError(path)

    from pythonnet import load

    load("netfx")
    import clr

    for path in assemblies:
        clr.AddReference(str(path))
    from ZOSAPI import ZOSAPI_Connection

    return ZOSAPI_Connection()


def measure(system, settings):
    """Read one explicit wave and field. GetOperandValue leaves the merit function intact."""
    from ZOSAPI import SystemType
    from ZOSAPI.Editors.MFE import MeritOperandType
    from ZOSAPI.SystemData import FieldType

    if system.Mode != SystemType.Sequential:
        raise ValueError("expected a sequential optical system")
    fields = system.SystemData.Fields
    waves = system.SystemData.Wavelengths
    if fields.GetFieldType() != FieldType.Angle:
        raise ValueError("this example requires angular fields")
    for key in ("wave_index", "field_index", "sampling_requested"):
        if type(settings[key]) is not int or settings[key] < 1:
            raise ValueError(f"{key} must be a positive integer")
    wi, fi = settings["wave_index"], settings["field_index"]
    if wi > waves.NumberOfWavelengths or fi > fields.NumberOfFields:
        raise ValueError("wave or field index outside the loaded system")
    wave, field = waves.GetWavelength(wi), fields.GetField(fi)
    if wave is None or field is None or not wave.IsActive or not field.IsActive:
        raise ValueError("wave or field is inactive")

    sampling = settings["sampling_requested"]
    observed = {
        "wave_index": int(wave.WavelengthNumber),
        "wavelength_nm": round(float(wave.Wavelength) * 1000, 9),
        "field_index": int(field.FieldNumber),
        "field_xy_deg": [float(field.X), float(field.Y)],
        "sampling_requested": sampling,
    }
    # Preserve actual settings for the worker's mismatch check. Do not measure
    # a different wavelength or field and present it under the requested label.
    if observed != settings:
        return {"settings": observed, "values": {"RELI": None}, "reason": "SETTINGS_MISMATCH"}
    value = float(system.MFE.GetOperandValue(MeritOperandType.RELI, sampling, wi, float(fi),
                                             0.0, 0.0, 0.0, 0.0, 0.0))
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"invalid RELI result: {value}")
    return {"settings": observed, "values": {"RELI": value, "unit": "1", "zero_reported": value == 0,
                                             "sampling_actual": None}}
