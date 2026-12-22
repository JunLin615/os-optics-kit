"""Read the original FFT MTF and FFT MTF vs field tables at one fixed focus."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re

from . import imaging_results as ir
from .zos import condition, count, decode, number, source_bytes, spectrum

_S = re.compile(r"Sagittal|弧矢|矢状", re.I)
_T = re.compile(r"Tangential|子午|切向", re.I)
_WARNING = re.compile(r"warn|message|inaccurate|too low|inadequate|insufficient|警告|消息|太低|不准确|不足", re.I)
_NUMBER = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)"
_FIELD_UNIT = r"(mm|毫米|deg(?:rees)?|°|度)"
_FIELD = re.compile(r"(?:Field|视场)\s*[:：]\s*" + _NUMBER + r"\s*" + _FIELD_UNIT, re.I)
_FREQUENCY_AXIS = re.compile(r"(?:(?:Spatial\s+)?Frequency\b|空间频率)\s*", re.I)
_MAX = re.compile(r"(?:Maximum\s+Y\s+Field|最大Y视场)\s*[:：]\s*" + _NUMBER, re.I)
_FREQ = re.compile(r"(?:Data for )?(?:Spatial Frequency(?: Data)?|空间频率数据)\s*[:：]\s*" + _NUMBER, re.I)
_BAND = re.compile(r"(?:数据|Data(?: for)?)\s+" + _NUMBER + r"(?:\s*(?:到|to)\s*" + _NUMBER
                   + r")?\s*([μµu]m|nm)\b", re.I)
_UNITS = re.compile(r"(?:周期|cycles?|lp)\s*(?:每|/|per)\s*(?:mm|millimet(?:er|re)s?|毫米)\b", re.I)


def _frequency_unit(text):
    if not _UNITS.fullmatch(text.strip(" \t.。()（）[]")):
        raise ValueError("expected spatial frequency in cycles/mm")


def _tables(data, scan, expected, setup):
    """Preserve header order and all warnings. Never infer S/T from position alone."""
    tables = []
    warnings = []
    active = label = maximum = None
    for n, raw in enumerate(decode(data).splitlines(), 1):
        text = raw.strip()
        if not text:
            continue
        if match := _BAND.match(text):
            wavelengths = [w["wavelength_nm"] for w in setup["waves"]]
            scale = 1 if match[3].lower() == "nm" else 1000
            printed = (float(match[1]) * scale, float(match[2] or match[1]) * scale)
            if any(abs(actual - expected_nm) > .050001
                   for actual, expected_nm in zip(printed, (min(wavelengths), max(wavelengths)))):
                raise ValueError("declared spectrum differs from printed wavelength range")
        if _WARNING.search(text) and not re.match(r"(?:文件|File)\s*[:：]", text, re.I):
            warnings.append({"line": n, "text": text})
            continue
        if scan and (match := _MAX.match(text)):
            unit = text[match.end():].strip(" \t.。")
            if unit and (not re.fullmatch(_FIELD_UNIT, unit, re.I)
                         or (unit.lower() in ("mm", "毫米")) != (setup["distance_mm"] != "inf")):
                raise ValueError("maximum field unit mismatch")
            maximum = number(match[1], "maximum field")
            continue
        if match := (_FREQ if scan else _FIELD).match(text):
            if label:
                raise ValueError("missing direction header")
            if scan:
                _frequency_unit(text[match.end():])
            label = match
            active = None
            continue
        s, t = _S.search(text), _T.search(text)
        if not scan and (head := _FREQUENCY_AXIS.match(text)):
            # Older exports put units in a separate line and repeat a bare axis in each table.
            end = min(s.start(), t.start()) if s and t else len(text)
            suffix = text[head.end():end].strip()
            if suffix and (s and t or suffix[0] in ":：([（" or "/" in suffix):
                _frequency_unit(suffix.lstrip(":："))
        if s and t:
            if not label or len(_S.findall(text)) != 1 or len(_T.findall(text)) != 1:
                raise ValueError(f"ambiguous direction header at line {n}")
            active = dict(label=label[1], unit=None if scan else label[2], order="ST" if s.start() < t.start() else "TS",
                          axis=[], S=[], T=[])
            tables.append(active)
            label = None
        elif active is not None:
            parts = text.split()
            if len(parts) != 3:
                raise ValueError(f"invalid MTF row at line {n}")
            axis, first, second = (number(v, "MTF row") for v in parts)
            if axis < 0 or (active["axis"] and axis <= active["axis"][-1]) or min(first, second) < 0:
                raise ValueError(f"invalid or duplicate MTF sample at line {n}")
            active["axis"].append(axis)
            active[active["order"][0]].append(first)
            active[active["order"][1]].append(second)
        elif label or re.match(r"^[+-]?\d+(?:\.\d+)?\s+[\d.]", text):
            raise ValueError(f"unlabelled MTF data at line {n}")
    if label or not tables or any(len(t["axis"]) != expected for t in tables):
        raise ValueError("incomplete MTF report or missing header")
    if scan:
        if any(t["axis"][0] != 0 or t["axis"][-1] != 1 for t in tables):
            raise ValueError("expected relative field coverage from zero to one")
        if len({float(t["label"]) for t in tables}) != len(tables):
            raise ValueError("duplicate frequency in field report")
    return tables, warnings, maximum


def _field(row, setup):
    chief = number(row["chief_y_mm"], "chief_y_mm")
    if setup["distance_mm"] == "inf":
        return dict(angle_deg=number(row["angle_deg"], "angle_deg"), chief_y_mm=chief)
    y = number(row["object_y_mm"], "object_y_mm")
    return dict(object_y_mm=y, angle_deg=math.degrees(math.atan2(-y, setup["distance_mm"])), chief_y_mm=chief)


def _axis(setup):
    return "angle_deg" if setup["distance_mm"] == "inf" else "object_y_mm"


def _setup(entry):
    chief = count(entry["chief_wave_index"], "chief_wave_index")
    waves = spectrum(entry)
    if chief > len(waves):
        raise ValueError("chief wave outside spectrum")
    return {**condition(entry), "waves": waves, "chief_wave_index": chief}


def _source(entry, setup, root, scan):
    if _setup(entry) != setup:
        raise ValueError("MTF prescription, version, distance, focus or spectrum mismatch")
    tables, warnings, maximum = _tables(source_bytes(root, entry), scan, count(entry["rows"], "rows"), setup)
    fields = [_field(f, setup) for f in entry["fields"]]
    axis = _axis(setup)
    positions = [f[axis] for f in fields]
    if not fields or len(positions) != len(set(positions)):
        raise ValueError("empty or duplicate field map")
    info = dict(path=entry["path"], sha256=entry["sha256"], grid=count(entry["grid"], "grid"), fields=fields,
                rows=entry["rows"], warnings=warnings, column_order=[t["order"] for t in tables])
    if scan:
        info.update(kind="INTERPOLATED_FIELD_CURVE", density=count(entry["density"], "density"))
        if len(fields) < 2 or positions[0] != 0 or any(a / positions[-1] >= b / positions[-1]
                                                       for a, b in zip(positions, positions[1:])):
            raise ValueError("expected a one-sided scan starting at the axis")
        if maximum is not None and abs(abs(maximum) - abs(positions[-1])) > 0.000051:
            raise ValueError("maximum field mismatch")
    else:
        info.update(kind="DIRECT_FFT")
        if len(fields) != len(tables):
            raise ValueError("direct field count mismatch")
        for position, table in zip(positions, tables):
            mm = table["unit"].lower() in ("mm", "毫米")
            if mm != (axis == "object_y_mm") or abs(float(table["label"]) - position) > 0.005001:
                raise ValueError("direct field order, unit or coordinate mismatch")
    return info, tables


def _direct(info, tables, frequencies, index):
    for slot, (field, table) in enumerate(zip(info["fields"], tables), 1):
        for frequency in frequencies:
            j = ir.frequency_index(table["axis"], frequency)
            if j is None:
                raise ValueError(f"frequency {frequency} cycles/mm missing from direct FFT")
            yield dict(**field, source=index, slot=slot, frequency_cyc_per_mm=frequency, grid=info["grid"],
                       S=table["S"][j], T=table["T"][j], warning=bool(info["warnings"]))


def _dips(table, direction):
    values = table[direction]
    for j, value in enumerate(values):
        if (not j or value <= values[j - 1]) and (j == len(values) - 1 or value <= values[j + 1]):
            yield table["axis"][j], value


def _compare_engine(entry, setup, root, direct, frequencies):
    if _setup(entry) != setup or len(setup["waves"]) != 1:
        raise ValueError("an Engine line needs matching conditions and a single wavelength")
    doc = ir.load(json.loads(source_bytes(root, entry)))
    identity = ir.identity(doc)
    if not identity.get("engine_input_hash") or not identity.get("run_result_hash"):
        raise ValueError("incomplete Engine identity")
    ir.check_run(doc, entry["run_identity"])
    line = entry["line_id"]
    field = _field(entry["field"], setup)
    matches = [r for r in direct if all(math.isclose(r[k], v, abs_tol=1e-7) for k, v in field.items())]
    if not matches:
        raise ValueError("no direct FFT at this Engine field")
    complete = identity["execution_outcome"] == "COMPLETED" and doc["execution"].get("complete", True) is True
    issues = [issue for issue in doc.get("issues") or []
              if issue.get("severity", issue.get("status")) in ("WARNING", "ERROR")]
    comparisons = []
    for direction in ir.DIRECTIONS:
        curve = ir.curve(doc, line, direction=direction)
        if curve["wavelength_nm"] != setup["waves"][0]["wavelength_nm"]:
            raise ValueError("Engine wavelength mismatch or absent line")
        quantities = [q for q in doc["quantities"] if isinstance(q, dict)
                      and q.get("quantity_id") == curve["quantity_id"]]
        if len(quantities) != 1:
            raise ValueError("ambiguous Engine MTF quantity")
        observation = (quantities[0].get("scope") or {}).get("observation_id")
        if identity["monitor"] and observation and observation != identity["monitor"]:
            raise ValueError("Engine MTF observation differs from the imaging monitor")
        if curve["unit"] not in (None, "1"):
            raise ValueError("expected dimensionless Engine MTF")
        key = direction[0].upper()
        for frequency in frequencies:
            measured, state = ir.value_at(curve, frequency)
            for row in matches:
                if row["frequency_cyc_per_mm"] != frequency:
                    continue
                comparable = (state == ir.KNOWN and curve["value_kind"] == "EXACT" and not row["warning"]
                              and complete and not issues and measured is not None)
                comparisons.append(dict(direction=direction, frequency_cyc_per_mm=frequency, source=row["source"],
                                        grid=row["grid"], engine_value=measured, engine_status=state, zos_value=row[key],
                                        zos_minus_engine=row[key] - measured if comparable else None))
    return dict(identity=identity, sha256=entry["sha256"], line_id=line, field=field, comparisons=comparisons,
                execution_complete=complete, issues=issues)


def mtf(spec, root=Path(".")):
    """Pair two report types. A relative field is a fraction of the object coordinate only."""
    if not spec["direct"] or not spec["versus_field"]:
        raise ValueError("both direct FFT and MTF vs field reports are required")
    setup = _setup(spec["direct"][0])
    axis = _axis(setup)
    frequencies = [number(f, "frequency", positive=True) for f in spec["frequencies_cyc_per_mm"]]
    if not frequencies or len(frequencies) != len(set(frequencies)):
        raise ValueError("expected distinct requested frequencies")
    tolerance = number(spec.get("recheck_tolerance", 1e-6), "recheck_tolerance", positive=True)
    sources = []
    direct = []
    for entry in spec["direct"]:
        info, tables = _source(entry, setup, root, False)
        direct.extend(_direct(info, tables, frequencies, len(sources)))
        sources.append(info)
    scans = []
    dips = []
    for entry in spec["versus_field"]:
        info, tables = _source(entry, setup, root, True)
        if scans and scans[0]["fields"] != info["fields"]:
            raise ValueError("different field maps for the same scan")
        endpoint = info["fields"][-1][axis]
        scans.append(info)
        labels = [float(t["label"]) for t in tables]
        for freq in frequencies:
            j = ir.frequency_index(labels, freq)
            if j is None:
                raise ValueError(f"frequency {freq} cycles/mm missing from MTF vs field")
            table = tables[j]
            for key in "ST":
                for u, value in _dips(table, key):
                    coordinate = endpoint * u
                    paired = [r for r in direct if r["frequency_cyc_per_mm"] == freq
                              and abs(r[axis] - coordinate) <= tolerance]
                    mapped = next((f for f in info["fields"] if abs(f[axis] - coordinate) < 1e-7), None)
                    dips.append(dict(source=len(sources), direction=key, frequency_cyc_per_mm=freq, relative_field=u,
                                     coordinate=coordinate, chief_y_mm=mapped["chief_y_mm"] if mapped else None,
                                     interpolated=value, rechecks=[dict(source=r["source"], grid=r["grid"],
                                     value=r[key], warning=r["warning"], offset=r[axis] - coordinate,
                                     chief_y_mm=r["chief_y_mm"]) for r in paired]))
            info.setdefault("curve", []).append(dict(frequency_cyc_per_mm=freq, relative_field=table["axis"],
                                                      S=table["S"], T=table["T"]))
        sources.append(info)
    for r in direct:
        r["in_scan"] = -1e-10 <= r[axis] / endpoint <= 1 + 1e-10
        for field in scans[0]["fields"]:
            if abs(field[axis] - r[axis]) < 1e-7 and abs(field["chief_y_mm"] - r["chief_y_mm"]) > 1e-5:
                raise ValueError("direct and scan chief heights disagree")
    if not any(r["in_scan"] for r in direct):
        raise ValueError("no direct FFT within the scan")
    minima = []
    for freq in frequencies:
        points = [r for r in direct if r["in_scan"] and r["frequency_cyc_per_mm"] == freq]
        for key in "ST":
            minima.append(dict(frequency_cyc_per_mm=freq, direction=key,
                               direct=min(r[key] for r in points),
                               direct_axis=min((r[key] for r in points if abs(r[axis]) < 1e-7), default=None),
                               field_axis=min(c[key][0] for scan in scans for c in scan["curve"]
                                              if c["frequency_cyc_per_mm"] == freq),
                               field=min(d["interpolated"] for d in dips
                                         if d["frequency_cyc_per_mm"] == freq and d["direction"] == key)))
    engine = [_compare_engine(e, setup, root, direct, frequencies) for e in spec.get("engine_lines", [])]
    warnings = sum(bool(s["warnings"]) for s in sources)
    incomplete = warnings or any(c["zos_minus_engine"] is None for e in engine for c in e["comparisons"])
    return dict(status="UNKNOWN" if incomplete else "COMPLETED", condition=setup, field_axis=axis,
                recheck_tolerance=tolerance, sources=sources, direct=direct, field_dips=dips,
                engine_lines=engine, summary=dict(minima=minima, reports_with_warnings=warnings,
                                                  dips_without_recheck=sum(not d["rechecks"] for d in dips)))
