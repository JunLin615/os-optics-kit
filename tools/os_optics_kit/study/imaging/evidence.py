"""Replay position receipts one unit at a time before comparing compact, paired tables."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from ... import workflow_common as wc
from ...design_scope import guard_delivery
from .assemblies import assemble, verify_table
from .focus import COMPACT, _check_position, exclusions, resolve
from .grids import SCHEMA
from .measurement import POSITION, evaluate
from .prescription import prepare
from .profile import require


def _replay(assembly: dict, position: dict, producer: dict) -> dict:
    """Recompute the requests and decisions on the original assembly. Never start a new optical job."""
    require(position.get("schema") == POSITION and position["producer"] == producer,
            "expected a full position from the same measurement producer")
    _check_position(position, assembly["profile"])
    readings = {level["raw"]["request_hash"]: level["raw"] for level in position["levels"]}

    def saved(request: dict) -> dict:
        key = request["request_hash"]
        if key == position.get("failed_request"):
            # No raw reading was delivered when the callback itself failed.
            error = {"OSError": OSError, "TimeoutError": TimeoutError}.get(position["reason"], RuntimeError)
            raise error()
        require(key in readings, "missing receipt for the reconstructed request", request_hash=key)
        return readings[key]

    result = evaluate(assembly, position["shift_mm"], producer, saved, settings=position.get("settings"))
    require(result["position_sha256"] == position["position_sha256"], "replayed evidence differs from saved position")
    compact = {name: position[name] for name in (
        "key", "catalog", "profile_sha256", "sample_id", "assembly_sha256", "position_sha256", "producer", "status", "ordinals",
        "shift_mm", "ttl_mm", "rear_mm", "min_mtf", "outcome", "admissible", "reason", "limiting")}
    compact.update({name: position[name] for name in ("settings", "convergence", "sampling_qualification")
                    if name in position})
    compact["schema"] = COMPACT
    return {**compact, "summary_sha256": wc.canonical_digest(compact)}


def collect(design: dict, nominal: dict, focused: Iterable[dict]) -> dict:
    """Replay one prescription over a whole batch and retain references to the raw position records."""
    guard_delivery("collect")
    p = design["profile"]
    require(prepare(design["project"], p, design["catalog"]["version"]) == design, "reimport the edited design")
    ordinals = nominal["ordinals"]
    producer = nominal["producer"]
    reference = _replay(assemble(design, ordinals=ordinals), nominal, producer)
    units: list[dict] = []
    seen: set[int] = set()
    table: dict = {}
    n, shifts = 0, None
    for saved in focused:
        if not units:
            table, n, shifts = saved["batch"], saved["n"], saved.get("shifts_mm")
            verify_table(p, table)
        index = saved["unit"]
        require(index not in seen and table == saved["batch"] and saved["n"] == n and saved.get("shifts_mm") == shifts,
                "mixed or repeated unit, batch or grid")
        seen.add(index)
        assembly = assemble(design, table, index, ordinals=ordinals)
        rows = [_replay(assembly, position, producer) for position in saved["positions"]]
        summary = resolve(p, rows, n, shifts_mm=shifts)
        require(saved == {**summary, "batch": table, "unit": index, "positions": saved["positions"]},
                "focus decision differs from replay")
        units.append({**summary, "batch": table, "unit": index, "positions": rows})
    require(table and len(units) == table["count"], "need one record for every batch unit")
    units.sort(key=lambda unit: unit["unit"])
    diagnostic = exclusions(p, (r for unit in units for r in unit["positions"]))
    return {"schema": SCHEMA, "producer": producer, "batch": table, "n": n, **({"shifts_mm": shifts} if shifts else {}),
            "designs": [{"nominal": reference, "units": units, "ordinals": ordinals, "exclusions": diagnostic}]}


def read_batch(path: Path) -> dict:
    """One JSON table or a directory of collected prescriptions on the same producer, batch and grid."""
    guard_delivery("read_batch")
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    require(files, "missing comparison data")
    data = wc.read_json(files[0])
    for file in files[1:]:
        more = wc.read_json(file)
        require(all(data.get(k) == more.get(k) for k in ("schema", "producer", "batch", "n", "shifts_mm")),
                "comparison directory mixes producers, batches or grids")
        data["designs"].extend(more["designs"])
    return data
