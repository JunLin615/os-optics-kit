"""Independent comparison and bounded exploration of observation requests."""

from __future__ import annotations

import json
import time

from ... import workflow_common as wc
from ._design import Design, candidate_request, diagnostics
from ._metrics import check_keys, compare
from ._run import SCHEMA, Runner, checkpoints

__all__ = ["candidate_request", "compare", "search"]


def search(plan: dict, *, directory=None, resume=False, workers=1, cache_dir=None, cancel=None) -> dict:
    """Measure a selected set of candidates or rerank supplied rows without running any.

    The single-evaluation request in the plan determines what is measured.
    Parameters, thresholds and goals remain editable. The directory stores optional
    measurement checkpoints. The cache directory holds separate observation evidence.
    """
    started = time.monotonic()
    if not isinstance(plan, dict):
        raise ValueError("expected a search plan object")
    metrics = plan.get("metrics", {})
    conditions = plan.get("conditions")
    if "rows" in plan:
        check_keys(plan, {"rows", "metrics", "conditions"}, "comparison")
        return compare(plan["rows"], metrics, conditions=conditions)
    json.dumps(plan, allow_nan=False)
    compare([], metrics, conditions=conditions)
    design = Design(plan)
    total = None if design.method == "local" else design.size + int(design.baseline)
    detail = {}
    runner = Runner(plan, cache_dir, workers, cancel, started)
    try:
        with checkpoints(directory, resume, runner):
            with runner.watch():
                if design.method == "local":
                    from ._local import solve
                    detail["solver"] = solve(runner, design)
                else:
                    runner.submit(design.proposals())
    finally:
        runner.close()

    summary = compare(runner.rows, metrics, conditions=conditions)
    diagnostics(summary, design)
    state = "completed"
    if runner.stop == "cancelled":
        state = "cancelled"
    elif runner.stop:
        state = "budget"
    elif not runner.rows or all(r["state"] == "skipped" for r in runner.rows):
        state = "skipped"
    elif any(r["state"] not in ("completed", "outside_bounds") for r in runner.rows):
        state = "partial"
    return wc.json_safe({"schema": SCHEMA, "plan": plan, "execution": state, "stop_reason": runner.stop,
                         "planned": total, "unlisted": None if total is None else total - len(runner.rows),
                         "cost": {**runner.used, "workers": workers, "elapsed_s": time.monotonic() - started},
                         "warnings": runner.warnings, **detail, **summary})
