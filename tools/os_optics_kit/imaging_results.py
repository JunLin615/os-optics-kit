"""Read an os-optics imaging analysis: one reader for every kit tool that uses its MTF curves.

The document is the output of ``os-optics results imaging RUN --monitor PLANE`` (or of
``RunResults.imaging(monitor, request)``): schema ``opensci.analysis_result``, analysis ``IMAGING``. The Engine states
one line per source and spectral line, ``<source>#<spectral index>`` (``SRC#0``, ``SRC1#2``), and for each line the
curves ``mtf_<direction>``, ``diffraction_limited_mtf_<direction>`` and ``geometric_mtf_<direction>`` with
``direction`` ``tangential`` or ``sagittal``, on that line's own frequency axis ``<line>.frequencies_cyc_per_mm``.

A requested polychromatic result is a separate entry ``<source>#poly`` with its own axis and spectrum.
Read its complex transfer using :func:`curve` with ``kind="otf"`` and :func:`otf_at`.
No sum is inferred from the individual MTFs.

Use the Engine's numbers as stored. Consistency checks can withhold a curve, never replace its samples.

* a curve is **usable** when its quantity's ``state`` is ``KNOWN`` or ``KNOWN_ZERO`` and its array exists. The Engine
  keeps arrays for quantities it declines (a geometric MTF outside its regime, a PSF window too small, a stand-in
  pupil): their quantity is ``OUT_OF_MODEL_SCOPE`` or ``UNKNOWN``, and such an array is never returned as a curve
  (``values`` is ``None``, ``reason`` and ``message`` say why; the raw array stays in the document);
* a usable curve whose convergence check failed (``convergence.converged`` false) keeps its values; its
  ``value_kind`` is ``QUANTITY_UNKNOWN`` and its ``status`` ``NOT_CONVERGED``;
* a ``None`` inside a usable array is a frequency beyond the PSF map's Nyquist frequency (``BEYOND_NYQUIST``).

``value_kind`` follows the evaluation adapter's rules (:func:`quantity_kind`): ``EXACT``, ``BOUNDED``,
``QUANTITY_UNKNOWN``, ``OUTSIDE_MODEL`` or ``NO_VALUE``.

Use :func:`load` for a document (a path, a parsed dict or the Engine's result object), :func:`lines` for the analysed
lines and :func:`curves` / :func:`curve` for the curves. :func:`value_at` reads a usable curve at a frequency of its own
axis (no interpolation). :func:`line_of_path` names the line of a run's path id (for example a monitor's
``outside_active_area`` crossing). Pure Python: no Engine, numpy or matplotlib import.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Sequence, TypeGuard

from . import workflow_common as wc
from .ray_fans import imaging_run_check
from .workflow_common import basis_facts

SCHEMA = "opensci.analysis_result"
ANALYSIS = "IMAGING"
DIRECTIONS = ("tangential", "sagittal")
#: Curve kinds, in the order tables list them.
CURVE_KINDS = ("mtf", "diffraction_limited_mtf", "geometric_mtf")
#: Engine states whose stored value is the model's value.
USABLE_STATES = ("KNOWN", "KNOWN_ZERO")
FREQUENCY_SUFFIX = ".frequencies_cyc_per_mm"
#: Frequency match of :func:`value_at`: relative to max(1, frequency) cycles/mm. The Engine stores a frequency with 9
#: significant digits, up to 5e-9 of its value away from the requested one.
FREQUENCY_MATCH = 1e-8
_LINE_OF_PATH = re.compile(r"^(.+?#\d+)(?=$|[:.~])")

# Statuses of a curve and of one of its values (the status column of the kit's MTF tables).
KNOWN = "KNOWN"
NOT_CONVERGED = "NOT_CONVERGED"
BEYOND_NYQUIST = "BEYOND_NYQUIST"
ABSENT = "ABSENT"


class ImagingDocumentError(ValueError):
    """A document that is not an os-optics imaging analysis (``code`` ``IMAGING_INVALID``)."""

    code = "IMAGING_INVALID"

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self)}


def _get(item: Any, key: str) -> Any:
    """Read a field only from a well-formed JSON object in the archived analysis."""
    return item.get(key) if isinstance(item, dict) else None


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def quantity_kind(state: str, value: Any, basis_kind: str | None, basis_failed: bool, converged: bool | None) -> str:
    """The kind of an analysis quantity's number: ``NO_VALUE`` without a finite number; ``OUTSIDE_MODEL`` for
    ``OUT_OF_MODEL_SCOPE`` or a failed validity check; ``BOUNDED`` for a bound; ``QUANTITY_UNKNOWN`` for ``UNKNOWN``,
    an ``ESTIMATE`` basis or a failed convergence check; ``EXACT`` for ``KNOWN`` / ``KNOWN_ZERO``."""
    if not _finite(value):
        return "NO_VALUE"
    if state == "OUT_OF_MODEL_SCOPE" or basis_failed:
        return "OUTSIDE_MODEL"
    if state == "BOUNDED" or basis_kind in ("LOWER_BOUND", "UPPER_BOUND"):
        return "BOUNDED"
    if state == "UNKNOWN" or basis_kind == "ESTIMATE" or converged is False:
        return "QUANTITY_UNKNOWN"
    if state in USABLE_STATES:
        return "EXACT"
    return "NO_VALUE"


def _decode(data: bytes) -> Any:
    # A Windows shell redirect ('>') writes UTF-16 with a byte-order mark.
    return json.loads(data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"))


def load(source: Any) -> dict[str, Any]:
    """The imaging document as a dict: from a path, a parsed dict, or the Engine's ``AnalysisResultV1``.

    Raises :class:`ImagingDocumentError` when it is not an imaging analysis."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        try:
            document = _decode(path.read_bytes())
        except OSError as exc:
            from . import workflow_common as wc

            raise wc.denied_read(exc) or ImagingDocumentError(f"{path}: {exc}") from None
        except (UnicodeDecodeError, ValueError) as exc:
            raise ImagingDocumentError(f"{path.name} is not JSON: {exc}") from None
    elif isinstance(source, dict):
        document = source
    else:
        dump = getattr(source, "model_dump", None)
        if not callable(dump):
            raise ImagingDocumentError(f"not an imaging analysis: {type(source).__name__}")
        document = dump(mode="json", by_alias=True)  # as 'os-optics results imaging' prints it ("schema", not "schema_")
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or document.get("analysis") != ANALYSIS \
            or not isinstance(document.get("arrays"), dict) or not isinstance(document.get("quantities"), list):
        raise ImagingDocumentError("not the output of 'os-optics results imaging' (schema opensci.analysis_result, "
                                   "analysis IMAGING, with quantities and arrays)")
    return document


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(document: dict[str, Any]) -> dict[str, Any]:
    """The analysis identity: ``identity.physical`` (engine build, input hash, run result hash, settings hash), the
    analysis version, the execution outcome, the monitor and the request as the Engine states it."""
    settings = document.get("settings") or {}
    return {**((document.get("identity") or {}).get("physical") or {}),
            "analysis_version": document.get("analysis_version"),
            "execution_outcome": (document.get("execution") or {}).get("outcome"),
            "monitor": settings.get("monitor"),
            "request": settings.get("request")}


def check_run(document: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """Whether an imaging document was computed from the run of ``identity`` (``RunResults.identity()``): its
    ``identity.physical`` ``engine_input_hash`` and ``run_result_hash`` against the run's. Returns ``{status MATCHED,
    document, run}`` only when both hashes are present and match. Otherwise raises ``IMAGING_RUN_MISMATCH``."""

    hashes = {"engine_input_hash": identity.get("engine_input_hash"), "run_result_hash": identity.get("result_hash")}
    check = imaging_run_check(document, {key: value for key, value in hashes.items() if isinstance(value, str)})
    # The fan comparison checks only stated hashes. Binding an analysis to a run needs both:
    # two different inputs can produce the same stored result.
    if not all(check["document"].get(key, "").strip() for key in hashes):
        check["status"] = "NOT_STATED"
    elif not all(check["run"].get(key, "").strip() for key in hashes):
        check["status"] = "NOT_VERIFIED"
    if check["status"] != "MATCHED":
        reason = {"MISMATCHED": "its engine_input_hash / run_result_hash differ from the run's",
                  "NOT_STATED": "the analysis must state both engine_input_hash and run_result_hash",
                  "NOT_VERIFIED": "the run must state both engine_input_hash and result_hash"}.get(
                      check["status"], check["status"])
        raise wc.WorkflowError("IMAGING_RUN_MISMATCH", f"the imaging analysis is not shown to be of this run: {reason}",
                               check=check)
    return check


def _quantities(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(q.get("quantity_id")): q for q in document.get("quantities") or [] if isinstance(q, dict)}


def _split(line_id: str) -> tuple[str, int | None]:
    source, _, index = line_id.rpartition("#")
    if index == "poly":
        return source, None
    try:
        return source, int(index)
    except ValueError:
        return line_id, None


def lines(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Every analysed line, sorted by source and spectral index: ``line_id``, ``source_id``, ``spectral_index``,
    ``wavelength_nm``, ``observation_id``, ``frequencies_cyc_per_mm`` (or ``None``), ``rays`` (the Engine's
    ``<line>.rays`` record or ``None``) and ``field_state`` / ``field_reason`` for a line the Engine reports without
    an arrival (``<line>.field``, ``NO_ARRIVAL``).

    A requested spectral sum follows the source's indexed lines, with a ``spectrum`` record and
    no single wavelength or spectral index. A requested source that is not a beam source (``<source>.field``, ``NOT_APPLICABLE``) is not a line: see
    :func:`unanalysed_fields`."""
    arrays = document.get("arrays") or {}
    found: dict[str, dict[str, Any]] = {}
    for qid, q in _quantities(document).items():
        prefix, _, name = qid.rpartition(".")
        if "#" not in prefix:
            continue
        scope = q.get("scope") or {}
        entry = found.setdefault(prefix, {"line_id": prefix, "source_id": scope.get("source_id"),
                                          "wavelength_nm": scope.get("wavelength_nm"),
                                          "observation_id": scope.get("observation_id")})
        if name == "field":
            entry["field_state"], entry["field_reason"] = q.get("state"), q.get("reason")
    for key in arrays:
        if key.endswith(FREQUENCY_SUFFIX):
            found.setdefault(key[:-len(FREQUENCY_SUFFIX)], {"line_id": key[:-len(FREQUENCY_SUFFIX)]})
    out = []
    for line_id, entry in found.items():
        source, index = _split(line_id)
        frequencies = arrays.get(line_id + FREQUENCY_SUFFIX)
        rays = arrays.get(line_id + ".rays")
        out.append({"line_id": line_id, "source_id": entry.get("source_id") or source, "spectral_index": index,
                    "wavelength_nm": entry.get("wavelength_nm"), "observation_id": entry.get("observation_id"),
                    "frequencies_cyc_per_mm": list(frequencies) if isinstance(frequencies, list) else None,
                    "rays": rays if isinstance(rays, dict) else None,
                    "field_state": entry.get("field_state"), "field_reason": entry.get("field_reason")})
        if line_id.endswith("#poly"):
            # A spectral sum has no single wavelength. Do not infer one from the reference line.
            spectrum = arrays.get(line_id + ".spectrum")
            out[-1].update(source_id=source, wavelength_nm=None, spectrum=spectrum if isinstance(spectrum, dict) else None)
    out.sort(key=lambda e: (str(e["source_id"]), e["spectral_index"] is None, e["spectral_index"]))
    return out


def line_of_path(path_id: Any) -> str | None:
    """The line (``<source>#<spectral index>``) a run's path belongs to: a path id is the line id, then the mark of a
    source's second polarization component (``:p1``) and its branches (``SRC#0``, ``SRC#0:p1``, ``SRC#0.1`` -> ``SRC#0``).
    ``None`` for anything else."""
    match = _LINE_OF_PATH.match(path_id) if isinstance(path_id, str) else None
    return match.group(1) if match else None


def unanalysed_fields(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Requested fields the Engine did not analyse as a line: ``<source>.field`` quantities (for example
    ``NOT_APPLICABLE`` / ``FIELD_NOT_A_BEAM_SOURCE``), with their state, reason and message."""
    out = []
    for qid, q in _quantities(document).items():
        prefix, _, name = qid.rpartition(".")
        if name == "field" and "#" not in prefix:
            out.append({"source_id": prefix, "state": q.get("state"), "reason": q.get("reason"),
                        "message": q.get("message")})
    return sorted(out, key=lambda e: e["source_id"])


def _pair(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(_finite(part) for part in value)


def _samples(raw: Any, size: int, *, pairs: bool) -> TypeGuard[list[Any]]:
    check = _pair if pairs else _finite
    return (isinstance(raw, list) and len(raw) == size and any(v is not None for v in raw)
            and all(v is None or check(v) for v in raw))


def _spectral_selection(request: dict[str, Any], spectrum: dict[str, Any],
                        lines: list[dict[str, Any]]) -> bool:
    """Match the recorded weights by wavelength. A request may order them differently."""
    weights = [_get(line, "weight") for line in lines]
    if not all(_finite(w) and 0 <= w <= 1 for w in weights) or not math.isclose(math.fsum(weights), 1, rel_tol=1e-12):
        return False
    waves = request.get("wavelengths_nm")
    requested = request.get("spectral_weights")
    if spectrum.get("weight_basis") != ("SOURCE_POWER" if requested is None else "REQUEST"):
        return False
    if waves is None:
        return requested is None
    if not isinstance(waves, list) or len(waves) != len(lines) or not all(_finite(w) and w > 0 for w in waves):
        return False
    if requested is not None:
        if (not isinstance(requested, list) or len(requested) != len(lines)
                or not all(_finite(w) and w > 0 for w in requested)):
            return False
        largest = max(requested)
        scaled = [w / largest for w in requested]
        total = math.fsum(scaled)
    used: set[int] = set()
    for i, wave in enumerate(waves):
        matches = [j for j, line in enumerate(lines) if abs(line["wavelength_nm"] - wave) <= 1e-6]
        if len(matches) != 1 or matches[0] in used:
            return False
        used.add(matches[0])
        if requested is not None and not math.isclose(weights[matches[0]], scaled[i] / total, rel_tol=1e-12):
            return False
    return True


def _spectral_transfer(fine: dict[str, Any], lines: list[dict[str, Any]], direction: str, size: int) -> bool:
    """Check phase-sensitive contributions on the common plane, never single-line MTFs."""
    key = "otf_" + direction
    transfer = fine.get(key)
    contrast = fine.get("mtf_" + direction)
    if not _samples(transfer, size, pairs=True) or not _samples(contrast, size, pairs=False):
        return False
    # Some summaries retain only the line identifiers. A partial set of OTFs is not a complete sum.
    parts = [entry.get(key) for entry in fine["lines"]] if any(key in e for e in fine["lines"]) else []
    if not all(_samples(part, size, pairs=True) for part in parts):
        return False
    for i, (pair, magnitude) in enumerate(zip(transfer, contrast)):
        if (pair is None) != (magnitude is None) or any((part[i] is None) != (pair is None) for part in parts):
            return False
        if pair is None:
            continue
        value = complex(*pair)
        if not math.isclose(abs(value), magnitude, rel_tol=1e-12, abs_tol=1e-12):
            return False
        if parts:
            combined = sum(line["weight"] * complex(*part[i]) for line, part in zip(lines, parts))
            if not math.isclose(abs(value - combined), 0, abs_tol=1e-12):
                return False
    return True


def _bound_spectrum(document: dict[str, Any], quantities: dict[str, dict[str, Any]], line_id: str,
                    scope: dict[str, Any], key: str, values: list[Any], frequencies: list[Any]) -> bool:
    """Verify a stored sum's inputs and finest grid before exposing its samples."""
    source, _ = _split(line_id)
    settings = document.get("settings")
    request = _get(settings, "request")
    monitor = _get(settings, "monitor")
    if (not isinstance(request, dict) or request.get("polychromatic") is not True or not monitor
            or scope.get("observation_id") != monitor or scope.get("source_id") != source
            or scope.get("wavelength_nm") is not None):
        return False
    if request.get("frequencies_cyc_per_mm") is not None and request["frequencies_cyc_per_mm"] != frequencies:
        return False
    fields = request.get("fields")
    if fields is not None and (not isinstance(fields, list) or source not in fields):
        return False
    arrays = document["arrays"]
    spectrum = arrays.get(line_id + ".spectrum")
    if (not isinstance(spectrum, dict) or spectrum.get("normalization") != "PER_LINE_DC"
            or spectrum.get("pixel_response") != "NONE"):
        return False
    lines = spectrum.get("lines")
    if not isinstance(lines, list) or not lines:
        return False
    ids: list[str] = []
    for line in lines:
        name, wave = _get(line, "line_id"), _get(line, "wavelength_nm")
        if (not isinstance(name, str) or name in ids or _split(name)[0] != source or _split(name)[1] is None
                or not _finite(wave) or wave <= 0):
            return False
        member = quantities.get(name + ".mtf_tangential")
        bound = _get(member, "scope")
        if (_get(member, "state") not in USABLE_STATES or _get(bound, "source_id") != source
                or _get(bound, "observation_id") != monitor or _get(bound, "wavelength_nm") != wave):
            return False
        ids.append(name)
    if not _spectral_selection(request, spectrum, lines):
        return False
    reference = _get(arrays.get(line_id + ".rays"), "reference_line_id")
    if reference is not None and reference not in ids:
        return False
    grids = arrays.get(line_id + ".sampling")
    if not isinstance(grids, list) or not grids or not isinstance(grids[-1], dict):
        return False
    fine = grids[-1]
    entries = fine.get("lines")
    if (not isinstance(entries, list) or [_get(row, "line_id") for row in entries] != ids
            or any(_get(row, "reason") for row in entries) or fine.get(key) != values):
        return False
    return _spectral_transfer(fine, lines, key.rsplit("_", 1)[1], len(frequencies))


def curve(document: dict[str, Any], line_id: str, kind: str = "mtf", direction: str = "tangential", *,
          _quantities_by_id: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """One curve of one line: ``line_id``, ``source_id``, ``wavelength_nm``, ``kind``, ``direction``,
    ``quantity_id``, ``unit``, ``state``, ``reason``, ``message``, ``model_basis`` (the Engine's model id),
    ``value_basis``, ``converged``, ``convergence_difference``, ``value_kind``, ``status``, ``usable``,
    ``frequencies_cyc_per_mm`` and ``values``.

    ``values`` is the Engine's array (``None`` entries beyond the Nyquist frequency) when the curve is usable, else
    ``None``. A complex OTF stores [real, imaginary] pairs. Status is ``KNOWN``, ``NOT_CONVERGED``,
    ``ABSENT`` (no such quantity), ``NO_CURVE`` (invalid array or binding) or the Engine's state."""
    if kind not in (*CURVE_KINDS, "otf"):
        raise ValueError(f"kind must be one of {', '.join(CURVE_KINDS)}, otf")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
    arrays = document.get("arrays") or {}
    quantities = _quantities_by_id if _quantities_by_id is not None else _quantities(document)
    qid = f"{line_id}.{kind}_{direction}"
    q = quantities.get(qid)
    source, _ = _split(line_id)
    frequencies = arrays.get(line_id + FREQUENCY_SUFFIX)
    record: dict[str, Any] = {"line_id": line_id, "source_id": source, "wavelength_nm": None, "kind": kind,
                              "direction": direction, "quantity_id": qid, "unit": None, "state": None,
                              "reason": None, "message": None, "model_basis": None, "value_basis": None,
                              "converged": None, "convergence_difference": None, "value_kind": "NO_VALUE",
                              "status": ABSENT, "usable": False,
                              "frequencies_cyc_per_mm": list(frequencies) if isinstance(frequencies, list) else None,
                              "values": None}
    if q is None:
        record["reason"] = "ABSENT"
        record["message"] = f"the imaging analysis states no {qid}"
        return record
    scope = q.get("scope") or {}
    convergence = q.get("convergence") or {}
    state = str(q.get("state"))
    record.update(source_id=scope.get("source_id") or source, wavelength_nm=scope.get("wavelength_nm"),
                  unit=q.get("unit"), state=state, reason=q.get("reason"), message=q.get("message"),
                  model_basis=q.get("basis"), value_basis=q.get("value_basis"),
                  converged=convergence.get("converged"), convergence_difference=convergence.get("difference"))
    ref = q.get("values_ref")
    # A legacy single-line document can omit the reference and use the quantity ID.
    # A reference that explicitly names a different source, component or direction cannot be used.
    monitor = _get(document.get("settings"), "monitor")
    bound = (ref in (None, qid) and scope.get("source_id", source) == source
             and (monitor is None or scope.get("observation_id", monitor) == monitor))
    raw = arrays.get(qid) if bound else None
    poly = line_id.endswith("#poly")
    aligned = (isinstance(frequencies, list) and all(_finite(f) and f >= 0 for f in frequencies)
               and _samples(raw, len(frequencies), pairs=kind == "otf")
               and (not poly or (ref == qid and _bound_spectrum(
                   document, quantities, line_id, scope, f"{kind}_{direction}", raw, frequencies))))
    usable = state in USABLE_STATES and aligned
    basis_kind, basis_failed = basis_facts(q.get("value_basis"))
    probe = None
    if aligned and isinstance(raw, list):
        probe = next((v[0] if kind == "otf" else v for v in raw if v is not None), None)
    record["value_kind"] = quantity_kind(state, probe, basis_kind, basis_failed, record["converged"])
    if not usable:
        record["status"] = "NO_CURVE" if state in USABLE_STATES else state
        if state in USABLE_STATES and record["reason"] is None:
            record["reason"] = "NO_CURVE"
            record["message"] = (f"{qid} does not match its spectrum, monitor, frequency axis or fine grid" if poly
                                 else f"{qid} has no valid array for this quantity and frequency axis")
        return record
    assert isinstance(raw, list)
    record.update(usable=True, values=list(raw), status=NOT_CONVERGED if record["converged"] is False else KNOWN)
    return record


def curves(document: dict[str, Any], *, kinds: Sequence[str] = CURVE_KINDS,
           directions: Sequence[str] = DIRECTIONS, line_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """:func:`curve` for every line (or ``line_ids``) x kind x direction, in that order."""
    quantities = _quantities(document)
    chosen = [e["line_id"] for e in lines(document)] if line_ids is None else list(line_ids)
    return [curve(document, line_id, kind, direction, _quantities_by_id=quantities)
            for line_id in chosen for kind in kinds for direction in directions]


def spectral_sampling(document: dict[str, Any], line_id: str) -> dict[str, Any]:
    """Stored grids and absolute differences for a named spectral sum.

    Keep only quantities with usable primary records. A spectral contribution is
    available only for a resolved grid of the corresponding combined complex OTF.
    """

    if not line_id.endswith("#poly"):
        raise ValueError("spectral_sampling needs a <source>#poly line")
    arrays = document["arrays"]
    raw = arrays.get(line_id + ".sampling")
    levels = raw if isinstance(raw, list) and all(isinstance(row, dict) for row in raw) else []
    differences = arrays.get(line_id + ".absolute_difference")
    sampling = []
    curve_keys = {f"{kind}_{direction}" for kind in ("mtf", "otf") for direction in DIRECTIONS}
    for level in levels:
        evidence = [{k: v for k, v in entry.items() if k not in curve_keys}
                    for entry in level.get("lines") or () if isinstance(entry, dict)]
        sampling.append({"launch_grid": level.get("launch_grid"), "lines": evidence})
    delta = {}
    for record in curves(document, line_ids=[line_id], kinds=("mtf", "otf")):
        if not record["usable"] or not levels:
            continue
        key = f"{record['kind']}_{record['direction']}"
        primary = record["values"]
        if levels[-1].get(key) != primary:
            continue
        mask = [v is None for v in primary]

        def matches(values: Any, *, pairs: bool) -> TypeGuard[list[Any]]:
            return _samples(values, len(primary), pairs=pairs) and [v is None for v in values] == mask

        for level, row in zip(levels, sampling):
            samples = level.get(key)
            if not matches(samples, pairs=record["kind"] == "otf"):
                continue
            row[key] = list(samples)
            if record["kind"] == "otf":
                contributions = [item for item in level.get("lines") or () if isinstance(item, dict)]
                for item, line in zip(contributions, row["lines"]):
                    if matches(item.get(key), pairs=True):
                        line[key] = list(item[key])
        if len(sampling) == 2 and key in sampling[0] and isinstance(differences, dict):
            values = differences.get(key)
            if matches(values, pairs=False):
                delta[key] = list(values)
    return {"sampling": sampling, "absolute_difference": delta or None}


def value_status(record: dict[str, Any], index: int) -> tuple[float | None, str]:
    """``(value, status)`` of a curve at one index of its frequency axis: the value when the curve is usable and the
    entry is finite (status ``KNOWN`` or ``NOT_CONVERGED``), else ``None`` with ``BEYOND_NYQUIST`` (a null entry of a
    usable curve) or the curve's status."""
    if record.get("kind") == "otf":
        raise ValueError("use otf_at for a complex OTF")
    values = record.get("values")
    if not record.get("usable") or values is None:
        return None, str(record.get("status"))
    value = values[index] if 0 <= index < len(values) else None
    if not isinstance(value, (int, float)) or not _finite(value):
        return None, BEYOND_NYQUIST
    return float(value), str(record["status"])


def frequency_index(frequencies: Sequence[Any] | None, frequency: float) -> int | None:
    """The index of ``frequency`` on a frequency axis (within :data:`FREQUENCY_MATCH`), or ``None``."""
    for i, f in enumerate(frequencies or ()):
        if _finite(f) and abs(float(f) - float(frequency)) <= FREQUENCY_MATCH * max(1.0, abs(float(frequency))):
            return i
    return None


def value_at(record: dict[str, Any], frequency: float) -> tuple[float | None, str]:
    """``(value, status)`` of a curve at a frequency of its own axis; ``(None, "FREQUENCY_NOT_SAMPLED")`` when the
    axis does not hold it (no interpolation: request the frequency in ``frequencies_cyc_per_mm``)."""
    index = frequency_index(record.get("frequencies_cyc_per_mm"), frequency)
    if index is None:
        if not record.get("usable"):
            return None, str(record.get("status"))
        return None, "FREQUENCY_NOT_SAMPLED"
    return value_status(record, index)


def otf_at(record: dict[str, Any], frequency: float) -> tuple[complex | None, str]:
    """Read a signed OTF at an exact frequency, preserving the quantity and sampling status."""

    if record.get("kind") != "otf":
        raise ValueError("otf_at needs a curve with kind='otf'")
    if not record.get("usable"):
        return None, str(record["status"])
    index = frequency_index(record.get("frequencies_cyc_per_mm"), frequency)
    if index is None:
        return None, "FREQUENCY_NOT_SAMPLED"
    pair = record["values"][index]
    if pair is None:
        return None, BEYOND_NYQUIST
    return complex(*pair), str(record["status"])


def scalar(document: dict[str, Any], line_id: str, name: str) -> dict[str, Any]:
    """A scalar quantity of a line (``strehl_ratio``, ``geometric_spot_rms_radius``, ``image_space_na``, ...):
    ``quantity_id``, ``value`` (``None`` unless the state is usable), ``unit``, ``state``, ``reason``, ``message``,
    ``value_kind`` and ``converged``."""
    q = _quantities(document).get(f"{line_id}.{name}")
    if q is None:
        return {"quantity_id": f"{line_id}.{name}", "value": None, "unit": None, "state": None, "reason": "ABSENT",
                "message": None, "value_kind": "NO_VALUE", "converged": None}
    state = str(q.get("state"))
    convergence = q.get("convergence") or {}
    value = q.get("value")
    basis_kind, basis_failed = basis_facts(q.get("value_basis"))
    kind = quantity_kind(state, value, basis_kind, basis_failed, convergence.get("converged"))
    return {"quantity_id": q.get("quantity_id"), "value": value if state in USABLE_STATES and _finite(value) else None,
            "unit": q.get("unit"), "state": state, "reason": q.get("reason"), "message": q.get("message"),
            "value_kind": kind, "converged": convergence.get("converged")}


__all__ = ["ABSENT", "ANALYSIS", "BEYOND_NYQUIST", "CURVE_KINDS", "DIRECTIONS", "FREQUENCY_MATCH", "ImagingDocumentError",
           "KNOWN", "NOT_CONVERGED", "SCHEMA", "USABLE_STATES", "basis_facts", "check_run", "curve", "curves", "file_sha256",
           "frequency_index", "identity", "line_of_path", "lines", "load", "otf_at", "quantity_kind", "scalar",
           "spectral_sampling", "unanalysed_fields", "value_at", "value_status"]
