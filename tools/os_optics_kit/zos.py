"""Read saved OpticStudio measurements or explicitly run a local standalone bridge.

All archive readers work without either optical application. External results keep
their own identity, field conventions and statuses throughout.
"""

from __future__ import annotations

import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re

from . import interop, workflow_common as wc


def number(raw, label, *, positive=False):
    try:
        value = float(raw)
    except (ValueError, TypeError):
        raise ValueError(f"expected a number for {label}") from None
    if isinstance(raw, bool) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"invalid {label}: {raw}")
    return value


def count(raw, label):
    value = number(raw, label, positive=True)
    if not value.is_integer():
        raise ValueError(f"expected a positive integer for {label}")
    return int(value)


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("expected a SHA-256 digest")
    return value.lower()


def name(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing {label}")
    return value.strip()


def condition(entry):
    """The declared prescription and bench setting, independent of the analysis grid."""
    distance = entry["distance_mm"]
    return dict(prescription_sha256=digest(entry["prescription_sha256"]), version=name(entry["version"], "version"),
                distance_mm="inf" if distance == "inf" else number(distance, "distance_mm", positive=True),
                focus_mm=number(entry["focus_mm"], "focus_mm"))


def source_bytes(root, entry):
    raw = (Path(root) / entry["path"]).read_bytes()
    if sha256(raw).hexdigest() != digest(entry["sha256"]):
        raise ValueError(f"file hash mismatch: {entry['path']}")
    return raw


def decode(raw):
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def csv_rows(raw):
    reader = csv.DictReader(io.StringIO(decode(raw), newline=""), strict=True)
    keys = reader.fieldnames
    if not keys or len(keys) != len(set(keys)) or any(not key for key in keys):
        raise ValueError("missing or duplicate CSV columns")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"invalid CSV width at line {reader.line_num}")
        yield row


def spectrum(spec):
    waves = []
    for i, pair in enumerate(spec["waves"], 1):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("expected [wavelength_nm, weight] pairs")
        wavelength, weight = pair
        nm = number(wavelength, "wavelength_nm", positive=True)
        waves.append(dict(index=i, wavelength_nm=nm, weight=number(weight, "weight", positive=True),
                          column=f"{nm:.12g}"))
    if not waves or len({w["column"] for w in waves}) != len(waves):
        raise ValueError("expected distinct explicit wavelengths in index order")
    return waves


def read_efno(path, *, version, prescription_sha256, wave_index, field_index, wavelength_nm):
    """Read EFNO<n> columns in a rim CSV. A sign pair repeats the same axial operand."""
    raw = Path(path).read_bytes()
    identity = dict(operand="EFNO", version=name(version, "version"), source_sha256=sha256(raw).hexdigest(),
                    prescription_sha256=digest(prescription_sha256), field_index=count(field_index, "field_index"))
    if number(wave_index, "wave_index") == 0 and wavelength_nm is None:
        identity.update(wave_index=0, wavelength_nm=None)
    else:
        identity.update(wave_index=count(wave_index, "wave_index"),
                        wavelength_nm=number(wavelength_nm, "wavelength_nm", positive=True))
    readings = {}
    for row in csv_rows(raw):
        if digest(row["rx"]) != identity["prescription_sha256"]:
            continue
        distance = "inf" if row["mm"] == "inf" else number(row["mm"], "mm", positive=True)
        focus = number(row["focus"], "focus")
        for key, raw_value in row.items():
            if not re.fullmatch(r"EFNO\d+", key):
                continue
            requested = count(key[4:], key)
            actual = row.get(key + "_actual")
            item = dict(**identity, distance_mm=distance, focus_mm=focus, sampling_requested=requested,
                        sampling_actual=count(actual, key + "_actual") if actual else None,
                        value=number(raw_value, key, positive=True))
            if readings.setdefault((distance, focus, requested), item) != item:
                raise ValueError("conflicting EFNO readings for the same setting")
    if not readings:
        raise ValueError("no EFNO readings for this prescription")
    return list(readings.values())


def main(argv=None):
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit zos", description=__doc__)
        sub = parser.add_subparsers(dest="action", required=True)
        for action, summary in (("reli", "audit spectral RELI CSVs"),
                                ("mtf", "pair direct FFT MTF and MTF vs field reports"),
                                ("proxy", "check screening errors on disjoint prescriptions"),
                                ("probe", "check standalone mode, license and build without loading a model"),
                                ("run", "run a trusted local adapter in a new standalone session")):
            command = sub.add_parser(action, help=summary, description=summary)
            live = action in ("probe", "run")
            if action == "probe":
                command.add_argument("--code", default="probe", help="standalone probe job code")
            else:
                command.add_argument("spec", type=Path, help="JSON specification, file paths relative to this file")
            command.add_argument("--out", type=Path, required=True, help="new job directory" if live
                                 else "new JSON report file")
            if live:
                command.add_argument("--bridge", type=Path, required=True, help="trusted local .py adapter or Windows .exe")
                command.add_argument("--replay", type=Path, help="previous attempt's .run.json")
                command.add_argument("--timeout-s", type=float, default=600, help="worker timeout in seconds")
                command.add_argument("--wait-s", type=float, default=600, help="lock timeout in seconds")
        args = parser.parse_args(argv)
        if args.action == "probe":
            from .zos_jobs import run

            return run({"code": args.code}, Path.cwd(), args.bridge, args.out, replay=args.replay, probe_only=True,
                       timeout_s=args.timeout_s, wait_s=args.wait_s)
        raw = args.spec.read_bytes()
        spec = json.loads(raw)
        json.dumps(spec, allow_nan=False)
        root = args.spec.parent
        if args.action == "run":
            from .zos_jobs import run

            return run(spec, root, args.bridge, args.out, replay=args.replay, timeout_s=args.timeout_s,
                       wait_s=args.wait_s)

        from .zos_mtf import mtf
        from .zos_reli import proxy, reli

        report = {"mtf": mtf, "reli": reli, "proxy": proxy}[args.action](spec, root)
        report["environment"] = interop.environment("os-optics-kit")
        report["spec_sha256"] = sha256(raw).hexdigest()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.out.open("x", encoding="utf-8", newline="\n") as out:
                out.write(wc.json_text(report))
        except FileExistsError:
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{args.out} already exists") from None
        return {"status": report["status"], "report": args.out, "summary": report["summary"]}

    return wc.emit(workflow)
