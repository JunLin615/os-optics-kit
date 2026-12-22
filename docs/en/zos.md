# Reading and replaying OpticStudio measurements

[External tools](interop.md) · English · [简体中文](../zh-CN/zos.md)

`os-optics-kit zos` can audit local archives without an Engine installation, a solver or a license.
Only `probe` and `run` start workers. Every command refuses to replace an output. A completed command describes
the audit, and individual measurements may still fall outside a design requirement.

## A small spectral example

Run this in an empty directory to write a synthetic example. For a real archive, take both digests
from the export record and verify the original bytes before interpreting the readings.

```python
from hashlib import sha256
from pathlib import Path
import json

csv = b"field,angle,chief_y,sampling,470,540,620\n1,0,0,80,1,1,1\n2,18,2,80,.55,.60,.65\n"
Path("fields.csv").write_bytes(csv)
setup = dict(prescription_sha256=sha256(b"synthetic lens").hexdigest(), version="example",
             distance_mm="inf", focus_mm=0)
source = dict(**setup, path="fields.csv", sha256=sha256(csv).hexdigest())
spec = dict(sources=[source], waves=[[470, 1], [540, 2], [620, 1]], chief_wave_index=2,
            sampling_requested=80, heights_mm=[0, 2], threshold=.5)
Path("spectral.json").write_text(json.dumps(spec), encoding="utf-8")
```

```sh
os-optics-kit zos reli spectral.json --out readings.json
```

The primary and weighted minima are both 0.60 at 2 mm. The report retains each row's angle in degrees,
chief intercept in mm, requested sampling and optional `sampling_actual`. `samp` and `chief540` (substitute
the chief wavelength) are accepted. An optional `target_mm` more than 0.00001 mm from the intercept flags
a mapping failure. Optional `weighted` and `zero` columns are checked. `axisEFNO` rows are skipped.

Declare the spectrum as [nm, positive weight] pairs in the original one-based wave order. Sum weighted
fractions at each field and divide by total weight before taking minima. Each channel is evaluated separately
between the first and last required signed heights. No threshold result is inferred between samples. Only
the requested setting supplies the nominal minimum and largest rebound. Other requests can expose a change of
side at a common height and angle. Equal values across requests do not establish convergence.

Check `summary.review_channels` for wavelengths or the weighted mean that need review. A change of side
at just one wavelength makes the audit `UNKNOWN` even if the weighted mean stays fixed. A measured value
below the threshold can still give a completed audit. `sampling_changes` counts differences between the
request and readback. A difference alone does not establish a measurement error.

A `Wave=0` declaration on a source or row, or an old `RELI` or `ri120` column, marks raw legacy evidence.
No wavelength is inferred. For explicit readings, any repeated spectrum, chief index, prescription digest,
version, `distance_mm` or `focus_mm` must agree with the acquisition record.
Adjacent reported zeros are grouped only at sampled positions. The arithmetic weighted result stays visible but
a zero input calls for review. Physical irradiance requires an independent radiometric analysis.

For axial EFNO, `os_optics_kit.zos.read_efno(path, version=..., prescription_sha256=..., wave_index=...,
field_index=..., wavelength_nm=...)` reads `rx,mm,focus` plus `EFNO40`, `EFNO80` and similar columns.
`EFNO80_actual` can record a readback. Each result keeps its sampling request and source digest. Conflicting
duplicates fail. Use `wave_index=0, wavelength_nm=None` for an unspecified wave.

## Direct FFT and an interpolated field scan

Each report path is relative to the input JSON. Repeat the recorded prescription digest, software version,
object distance and signed focus command on each source. Their equality is checked together with the spectrum.
These are declarations from the acquisition record. A text report by itself cannot prove a prescription or focus.

The next example uses the Python names from the first example. It writes two tiny synthetic reports for one
finite conjugate. The direct header orders S before T. The scan orders T before S.

```python
setup.update(distance_mm=50, waves=[[540, 1]], chief_wave_index=1, grid=128)
fields = [dict(object_y_mm=y, chief_y_mm=h) for y, h in [(0, 0), (-5, -1), (-10, -1.8)]]

def report(path, body, rows, **more):
    raw = body.encode("utf-8")
    Path(path).write_bytes(raw)
    return dict(**setup, path=path, sha256=sha256(raw).hexdigest(), fields=fields, rows=rows, **more)

fft = "".join(f"Field: {y} mm\nSpatial Frequency Sagittal Tangential\n0 1 1\n50 {s} {t}\n"
              for y, s, t in [(0, .9, .9), (-5, .5, .7), (-10, .6, .8)])
scan = "Spatial Frequency: 50 cycles/mm\nRelative Field Tangential Sagittal\n0 .9 .9\n.5 .68 .48\n1 .8 .6\n"
pair = dict(direct=[report("fft.txt", fft, 2)], versus_field=[report("field.txt", scan, 3, density=3)],
            frequencies_cyc_per_mm=[50])
Path("reports.json").write_text(json.dumps(pair), encoding="utf-8")
```

```sh
os-optics-kit zos mtf reports.json --out paired.json
```

The sagittal dip of 0.48 has a direct check of 0.50. `rows` is the expected export length per curve,
independent of FFT grid and scan density. UTF-8 and BOM-marked UTF-16 English and Chinese tables are supported.
Each direct FFT block requires a signed Field heading in mm (finite) or degrees (infinity). Finite fields use
the convention `atan2(-object_y_mm, distance_mm)`. A scan runs from zero to one relative field along the
declared meridian. Its coordinate scales the last object field. A dip between chief intercepts has no
inferred image height. `recheck_tolerance` defaults to 0.000001 object mm or degrees. Rechecks retain their
offset, direction, grid and warning. Direct points outside the scan stay in the report and out of its minima.
Missing requested frequencies, incomplete tables and conflicting identities are rejected.

Use cycles/mm for both reports. Each scan frequency heading must carry the unit. The direct FFT may
state it separately or in a column heading. Bare direct headings remain readable for older archives.
Check the original export settings in that case. Printed wavelengths in µm or nm and any units on the
maximum field must agree with the declared conditions.

Optional `engine_lines` entries carry the same conditions, spectrum and chief index, plus `path` and `sha256` of
a saved imaging analysis, `run_identity` (the Engine's `engine_input_hash` and `result_hash`), `line_id` and
one `field` matching a direct point. Only a matching single wavelength is supported. The kit checks both Engine
hashes, reads each direction at an actual sampled frequency and keeps the Engine's status. It omits differences
on warned, incomplete, unknown or unconverged values. The MTF must be dimensionless and a recorded
observation must agree with the imaging monitor.

## Checking a local screening proxy

`os-optics-kit zos proxy screening.json --out errors.json` evaluates user-supplied fractions only. No plugin,
model or calibration data ships with the kit. Record the provenance and permission to use the measurements locally.
The spec supplies `source`, `proxy_version`, solver `version`, `waves`, `sampling_requested`, `threshold` and a
positive `guard` in fractional units. Provide disjoint sets `calibration`, `holdout` and `queries`. Each row has
`prescription_sha256`, `version`, `sampling_requested`, `angle_deg`, `zero_band` (boolean) and a `predicted` array
in wave order. Both reference sets also require positive `measured` arrays from explicit native readings.

Signed errors in percentage points are 100 times prediction minus measurement. The larger of the supplied
guard and the largest absolute calibration error sets the review margin. A larger held-out error forces
explicit measurement. So do missing colors, nonpositive values, an unknown or present zero band, changed
settings, proximity to the threshold on any channel or its weighted mean, and values outside the calibrated
angle or per-channel ranges. These ranges cannot certify an unfamiliar lens. `SCREEN_ONLY` allows triage only.

## Optional standalone jobs

### One explicit RELI measurement on Windows

Use a licensed Windows installation with direct .NET Framework access to `ZOSAPI_Interfaces.dll` and
`ZOSAPI.dll` in one trusted directory. Copy the [standalone adapter](../examples/zos/standalone_reli.py)
from the source tree into a private working directory together with your own sequential `lens.zmx`.
The adapter uses [Python.NET](https://pythonnet.github.io/pythonnet/python.html) with the `netfx` runtime.
Use a compatible 64-bit CPython environment with the kit and [pythonnet 3.2.1](https://pypi.org/project/pythonnet/3.2.1/)
available to the same interpreter. Confirm your installation supports this combination. No commercial
assemblies are included. The example performs no installation, registry search or download.

In PowerShell, start in that working directory. Change the wave and field entries below to match your model
before running the block. Indices start at one. This example expects wave 2 at 550 nm and angular field 3
at (0°, 15°). Use JSON integers for indices and sampling, decimal numbers for wavelength and angles.

```powershell
$env:OS_OPTICS_ZOS_DIR = (Resolve-Path -LiteralPath (Read-Host 'Trusted OpticStudio directory')).Path
os-optics-kit zos probe --bridge standalone_reli.py --out build-check --timeout-s 120
if ($LASTEXITCODE -ne 0) { throw 'Inspect build-check before continuing' }
$build = (Get-Content -LiteralPath build-check/probe.json -Raw | ConvertFrom-Json).version
$job = @"
{
  "code": "one-wave",
  "model": "lens.zmx",
  "version": "$build",
  "settings": {
    "wave_index": 2,
    "wavelength_nm": 550.0,
    "field_index": 3,
    "field_xy_deg": [0.0, 15.0],
    "sampling_requested": 60
  }
}
"@
New-Item -ItemType File -Path one-wave.json -Value $job -ErrorAction Stop | Out-Null
os-optics-kit zos run one-wave.json --bridge standalone_reli.py --out first --wait-s 120 --timeout-s 300
```

`probe` starts a fresh standalone application and records `mode`, `licensed` and the actual build in
`build-check/probe.json`. It closes the instance without opening a model. `run` checks those conditions again,
loads only a staged model copy, and verifies the load return, current file and status. The adapter reads
the active wave and field numbers, converts wavelength from µm to nm and reads both field coordinates in
degrees. Any mismatch skips the operand and leaves the observed settings in `first/readback.json`.
For a match, the adapter calls `GetOperandValue` once for RELI with the explicit wavelength, field and
sampling request. The fraction is in `values.RELI`. The operand does not report its actual sampling, so
`sampling_actual` remains null. A returned zero calls for investigation. The adapter never saves the model
or edits its merit function. The worker calls `CloseApplication()` in a `finally` block for standalone sessions.

### Windows .NET Framework example

For installations with the 64-bit .NET Framework compiler, copy [standalone_reli.cs](../examples/zos/standalone_reli.cs)
and your own text ZMX into a new private folder. The example uses the installed API assemblies directly. It has
been exercised on one licensed Windows installation reporting build `190513`. The Python adapter above depends
on local Python.NET and API compatibility. If the worker exits without returning evidence, the job fails even
when the process exit code is zero.

```powershell
$env:OS_OPTICS_ZOS_DIR = (Resolve-Path -LiteralPath (Read-Host 'Trusted OpticStudio directory')).Path
$zos = $env:OS_OPTICS_ZOS_DIR
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (Test-Path .\StandaloneReli.exe) { throw 'Use a fresh directory' }
& $csc /nologo /warnaserror+ /platform:x64 "/r:$zos\ZOSAPI.dll" "/r:$zos\ZOSAPI_Interfaces.dll" `
    /r:System.Web.Extensions.dll /out:StandaloneReli.exe standalone_reli.cs
if ($LASTEXITCODE -ne 0) { throw 'Check the local SDK and assembly paths' }
os-optics-kit zos probe --bridge .\StandaloneReli.exe --out native-check --timeout-s 120
if ($LASTEXITCODE -ne 0) { throw 'Inspect native-check before continuing' }
$build = (Get-Content -LiteralPath native-check/probe.json -Raw | ConvertFrom-Json).version
```

Use the `$job` block above with the build just read, your filename and your wave and angular field. Write
`one-wave.json` as shown there. Use the same executable for measurement and any replay.

```powershell
os-optics-kit zos run one-wave.json --bridge .\StandaloneReli.exe --out native-first --timeout-s 300
```

This sample accepts a single sequential configuration in text `.zmx` with angular fields, `FTYP` and a numbered
`WAVM` row. Export such a copy separately if needed. Wavelengths are read in µm and compared in nm. The sample
checks the requested row against the active count before reading the matching `WLEN` operand in its second
integer column. An out-of-range request can otherwise return the last wavelength on the tested installation.
It also verifies both coordinates of the active field before calling `RELI`. The readback records the requested
sampling and leaves the actual sampling unknown. A completed run establishes a native operand reading for
those conditions. It does not measure independent physical irradiance.

Only select an executable you built or reviewed. The kit copies it into the private job directory as `adapter.exe`
and supplies the SHA-256 of `request.json` as one argument. A custom worker must verify its inputs, open a new
standalone instance, close it, and return the same probe and readback records as the Python worker. The job
directory is a staging area with the caller's permissions. Keep installed dependencies and catalogs trusted
and versioned separately. Do not distribute the local binaries, models or worker logs.

### Failure records and retries

Inspect `worker.log`, `probe.json` and any `readback.json` before retrying. A probe can fail before an application
exists, in which case only the log and job record diagnose the failure. For a new attempt with unchanged inputs,
run the following command in the same directory. A corrected model, adapter, setting or build requires a new job.

```sh
os-optics-kit zos run one-wave.json --bridge standalone_reli.py --out retry --replay first/one-wave.run.json
```

Supply only a trusted Python adapter. It runs with the account's permissions under `-I`. Keep all outputs
private. A custom adapter exposes `connection()` and `measure(system, settings)`. The worker calls
`CreateNewApplication()` on the connection. The measurement returns JSON containing `settings` read back
from the system and nonempty `values`. The Python worker checks the active model file before and after
measurement. `values.RELI` must be a nonnegative JSON number. If supplied, `unit` must be `"1"` and
`zero_reported` must agree with the reading. Metadata alone cannot supply a missing measurement.
The kit never loads an adapter named inside an archive.

Use only a standalone connection. The kit never attaches to a user window. The per-user file lock serializes
cooperating kit jobs across processes. Other accounts, independent clients and detached applications are outside
that lock. On timeout the kit targets the worker process tree. Check for detached processes before a retry.
The request digest covers job code, model bytes, adapter bytes, expected version and settings. External
catalogs and installed modules must be pinned separately. On a retry keep the same inputs, use a fresh
directory and name the most recent record. Every attempt keeps a separate log, any probe and readback files,
and a `CODE.run.json` with queue time, wall time, exit, request hash and attempt number. A settings mismatch
fails even if the worker returned zero.

Exit 0 means completed, 2 means review is needed, 4 is a refused request or failed job, and 130 is interruption.
