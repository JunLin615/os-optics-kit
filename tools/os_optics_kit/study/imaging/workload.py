"""Deterministic timing manifests and per-cycle evidence for an in-process measurement worker."""
from __future__ import annotations

from decimal import Decimal
import os
from pathlib import Path
import time

from ... import workflow_common as wc
from ...design_scope import guard_delivery
from ...cad.lens_model import decimal_text
from .. import bench, resources
from .assemblies import batch, sample_id
from .focus import offsets
from .measurement import producer
from .profile import check_profile, positive, require


def manifest(profile: dict, spec: dict, phase: str, *, smoke: bool = False, radius_scale: float = 1) -> dict:
    """Make the order and paired unit addresses inspectable before any evaluation or timing."""
    check_profile(profile)
    require(spec["schema"] == "os-optics-kit.imaging-workload.v1" and
            phase in ("search", "validation", "refinement") and positive(radius_scale), "invalid workload")
    actions = []
    if phase == "search":
        for index, r in enumerate(spec["cases"]):
            actions.append({"action": "read", "case": index, "radius_mm": r, "expected_failure": r is None})
        for i, seq in enumerate(spec["sequences"]):
            for j in range(min(seq["count"], 2) if smoke else seq["count"]):
                radius = Decimal(seq["start_mm"]) + j * Decimal(seq["step_mm"])
                actions.append({"action": "quick", "sequence": i, "index": j, "radius_mm": decimal_text(radius)})
        section = spec["development"]
        table = batch(profile, "development", section["name"], section["seed"])
        units = section["units"]
    else:
        section = spec["validation"]
        table = batch(profile, "validation", section["name"], section["seed"])
        units = list(range(table["count"]))
    require(units and len(set(units)) == len(units), "a unit must occur once per design")
    for r in spec["design_radii_mm"]:
        if phase == "search":
            actions.append({"action": "nominal", "radius_mm": r})
        for unit in units[:1] if smoke else units:
            actions.append({"action": "unit", "unit": unit, "radius_mm": r, "sample_id": sample_id(table, unit)})
    for item in actions:
        if item["radius_mm"] is not None:
            item["radius_mm"] = decimal_text(Decimal(str(item["radius_mm"])) * Decimal(str(radius_scale)))
    return {"schema": spec["schema"], "phase": phase, "smoke": smoke, "profile": profile, "spec": spec,
            "table": table, "actions": actions, "order_sha256": wc.canonical_digest(actions)}


def _io() -> dict:
    try:
        rows = Path("/proc/self/io").read_text().splitlines()
    except OSError:
        return {}
    return {name: int(n) for line in rows for name, n in [line.split(": ")]
            if name in ("rchar", "wchar", "read_bytes", "write_bytes")}


def write_inputs(plan: dict, out: Path) -> Path:
    directory = wc.prepare_output(out, False)
    wc.write_json(directory / "manifest.json", plan)
    for index, case in enumerate(plan.get("case_projects", [])):
        wc.write_json(directory / "inputs" / f"{index}.json", case)
    return directory


def _coverage(counts: dict, item: dict, result: dict, plan: dict, requests: set[str]) -> None:
    """A mechanical rejection can cost time but cannot supply a full optical timing."""
    if item["action"] == "read":
        return
    profile, n = plan["profile"], plan["n"]
    remaining = {0.0}
    if item["action"] == "unit":
        stroke = profile["half_stroke_um"]
        remaining = set(offsets(stroke, 2 * n)[1::2] if plan["phase"] == "refinement" else offsets(stroke, n))
    counts["planned_positions"] += len(remaining)
    for row in result.get("positions", [result]):
        levels = row.get("levels", [row] if "raw" in row else [])
        counts["calls"] += len(levels) + int("failed_request" in row)
        counts["physical_vetoes"] += int(row.get("status") == "PHYSICAL_VETO")
        quick = item["action"] == "quick"
        shift = 0.0 if quick else row.get("shift_mm")
        if row.get("status") in ("MEASURED", "CONVERGED"):
            fixed = len(profile["pupil_samples"]) == 1
            require(shift in remaining and [level["samples"] for level in levels] == profile["pupil_samples"][:len(levels)]
                    and (((quick or fixed) and row["status"] == "MEASURED" and len(levels) == 1) or
                         (not quick and row["status"] == "CONVERGED" and len(levels) >= 2 and
                          row.get("comparisons") and row["comparisons"][-1]["converged"]))
                    and all(level["status"] == "MEASURED" for level in levels[-2:]),
                    "missing or repeated measurement, pupil levels or convergence evidence")
            remaining.remove(shift)
            counts["measured_positions"] += 1
        for level in levels:
            raw, lock = level.get("raw", {}), level.get("focus_lock", {})
            # Paired units share a sample ID, but their physical requests differ by design.
            request_hash = raw.get("request_hash")
            require(raw.get("producer") == plan["producer"] and level.get("receipt_sha256") == wc.canonical_digest(raw)
                    and raw.get("status") == level["status"] and raw.get("pupil_samples") == level["samples"]
                    and isinstance(request_hash, str) and request_hash and request_hash == lock.get("request_hash")
                    and lock.get("focus_mm") == shift
                    and lock.get("sample_id") == item.get("sample_id", "nominal"),
                    "timing receipt differs from the planned producer, sample or focus")
            require(request_hash not in requests, "measurement request reused within a timing cycle")
            requests.add(request_hash)
            key = str(level["samples"])
            densities = counts["pupil_levels"]
            densities[key] = densities.get(key, 0) + 1


def replay_cycles(plan: dict, out: Path, worker) -> dict:
    """Persist every action, including failures. A local timing never attests host resource enforcement."""
    guard_delivery("replay_cycles")
    require(type(plan.get("n")) is int and plan["n"] > 0, "supply the positive grid size n for timing")
    source = plan.get("producer", {})
    require(isinstance(source, dict) and source.keys() == {"kind", "name", "revision", "wheel_sha256"}
            and source == producer(**source), "identify the timing producer")
    require(plan["actions"] and plan["order_sha256"] == wc.canonical_digest(plan["actions"]),
            "timing actions changed after planning")
    directory = write_inputs(plan, out)
    cycles: list[dict] = []
    spec = plan["spec"]
    warmup, measured = (spec["warmup"], spec["measured"]) if plan["phase"] == "search" else (0, 1)
    require(type(warmup) is int and warmup >= 0 and type(measured) is int and measured > 0, "invalid cycles")
    environment = bench.environment()
    environment.update(workers=1, start_method="in-process", threads={k: os.getenv(k) for k in resources.THREAD_VARIABLES})
    try:
        environment["cpu"] = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                                   if line.startswith("model name") and ":" in line), None)
    except OSError:
        environment["cpu"] = None
    for index in range(warmup + measured):
        folder = directory / f"cycle-{index}"
        folder.mkdir()
        seen: dict[str, int] = {}
        requests: set[str] = set()
        coverage = {"planned_positions": 0, "measured_positions": 0, "physical_vetoes": 0,
                    "calls": 0, "pupil_levels": {}}
        io = _io()
        start, cpu = time.perf_counter_ns(), time.process_time_ns()
        for i, item in enumerate(plan["actions"]):
            start_one, cpu_one = time.perf_counter_ns(), time.process_time_ns()
            result = worker(item)
            _coverage(coverage, item, result, plan, requests)
            seen[result["status"]] = seen.get(result["status"], 0) + 1
            wc.write_json(folder / f"{i:04d}.json", {"input": item, "result": result,
                          "cpu_ns": time.process_time_ns() - cpu_one, "wall_ns": time.perf_counter_ns() - start_one})
        seconds = (time.perf_counter_ns() - start) / 1e9
        cpu_seconds = (time.process_time_ns() - cpu) / 1e9
        after = _io()
        cycles.append({"cycle": index, "warmup": index < warmup, "states": seen, "optical": coverage,
                       "wall_s": seconds, "cpu_s": cpu_seconds,
                       "actions_per_s": len(plan["actions"]) / seconds, "peak_memory_bytes": resources.peak_memory_bytes(),
                       "persisted_bytes": sum(f.stat().st_size for f in folder.iterdir()),
                       "io": {k: after[k] - io[k] for k in after.keys() & io.keys()} or None})
    timed = cycles[warmup:]
    optical = [c["optical"] for c in timed]
    evidence = "UNMEASURED" if not any(c["measured_positions"] for c in optical) else (
        "PARTIAL" if plan["smoke"] or source["kind"] != "engine" or any(
            c["measured_positions"] != c["planned_positions"] for c in optical) else "MEASURED")
    report = {"environment": environment, "phase": plan["phase"], "smoke": plan["smoke"],
              "optical_evidence": evidence, "producer": plan.get("producer"), "kit": plan.get("kit"),
              "manifest_sha256": wc.sha256_file(directory / "manifest.json"),
              "order_sha256": plan["order_sha256"], "actions_per_cycle": len(plan["actions"]), "cycles": cycles,
              "max_cpu_core_hours": max(c["cpu_s"] for c in timed) / 3600,
              "max_wall_hours": max(c["wall_s"] for c in timed) / 3600}
    wc.write_json(directory / "timing.json", report)
    return report
