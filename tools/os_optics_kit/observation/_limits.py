"""Budgets for one observation. No memory probe, engine import or service unless requested."""

from __future__ import annotations

import contextlib
import math
import time
from typing import Any


class Stopped(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


class Limits:
    """One shared clock. Engine limits apply at checkpoints and postprocessing stops between operations."""

    def __init__(self, budget, cancel=None):
        if not isinstance(budget, dict):
            raise ValueError("budget must be an object")
        for key, value in budget.items():
            if key in {"max_traces", "max_samples", "max_storage_bytes", "max_crossings"}:
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"{key} must be a nonnegative integer")
            elif key in {"time_limit_s", "max_memory_mib"}:
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value) or value <= 0):
                    raise ValueError(f"{key} must be finite and positive")
            else:
                raise ValueError(f"unknown budget key {key!r}")
        self.budget = budget
        self.cancel = cancel
        self.start = time.monotonic()
        self.probe = None
        self.cost: dict[str, Any] = {
            "traces": 0, "samples": 0, "operations": 0, "storage_bytes": 0, "peak_memory_bytes": None,
        }

    def _peak(self, reading):
        if reading is not None:
            self.cost["peak_memory_bytes"] = max(self.cost["peak_memory_bytes"] or 0, reading)

    def check(self, *, memory=True):
        event = self.cancel
        if event is not None and (event.is_set() if hasattr(event, "is_set") else event()):
            raise Stopped("cancelled", "cancelled by caller")
        if time.monotonic() - self.start >= self.budget.get("time_limit_s", math.inf):
            raise Stopped("budget", "time_limit_s reached")
        if memory and "max_memory_mib" in self.budget:
            if self.probe is None:
                from os_optics.run_monitor import process_memory_probe

                self.probe = process_memory_probe()
            size = self.probe() if self.probe is not None else None
            if size is None:
                raise Stopped("budget", "max_memory_mib cannot be measured on this host")
            self._peak(size)
            if size >= self.budget["max_memory_mib"] * 2**20:
                raise Stopped("budget", "max_memory_mib reached")

    def before_trace(self, count, *, exact=True, passes=1):
        self.check()
        if self.cost["traces"] + passes > self.budget.get("max_traces", math.inf):
            raise Stopped("budget", f"max_traces reached, request needs {passes} Engine trace pass(es)")
        if "max_samples" in self.budget:
            if not exact:
                raise Stopped("budget", "emission sample count unavailable for max_samples")
            if self.cost["samples"] + count > self.budget["max_samples"]:
                raise Stopped("budget", f"{count} launch samples would exceed max_samples")

    def before_save(self, size):
        self.check()
        if self.cost["storage_bytes"] + size > self.budget.get("max_storage_bytes", math.inf):
            raise Stopped("budget", f"saving {size} bytes would exceed max_storage_bytes")

    @contextlib.contextmanager
    def monitor(self, outer=None):
        """Keep the caller's progress and stop controls. Only change them during this evaluation."""
        from os_optics.run_control import RunStopped
        from os_optics.run_monitor import RunMonitor

        maximum = self.budget.get("max_memory_mib")
        monitor = outer if outer is not None else RunMonitor(interval_s=0.1, preflight=False)
        progress, original_limit = monitor.on_progress, monitor.max_memory_bytes
        if maximum is not None:
            monitor.max_memory_bytes = min(original_limit or math.inf, max(1, int(maximum * 2**20)))
        stop = None

        def changed(snapshot):
            nonlocal stop
            if snapshot.get("phase") == "trace" and snapshot.get("event") == "phase_started":
                self.cost["traces"] += 1
            if progress is not None:
                progress(snapshot)
            try:
                self.check(memory=False)
            except Stopped as error:
                stop = error
                monitor.cancel(str(error))

        monitor.on_progress = changed
        try:
            yield monitor
        except RunStopped as exc:
            status = "cancelled" if exc.cause == "CALLER" else "budget"
            raise (stop or Stopped(status, str(exc))) from exc
        finally:
            monitor.on_progress, monitor.max_memory_bytes = progress, original_limit
            self._peak(monitor.peak_memory_bytes)

    def summary(self):
        return {**self.cost, "elapsed_s": round(time.monotonic() - self.start, 6)}
