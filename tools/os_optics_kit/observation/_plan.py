"""Select the smallest common evidence for independent, caller-selected measurements."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Any

from .catalog import _OPERATIONS
from .evidence import (
    SCHEMA, ObservationCache, _read, bind_reference, digest, from_run, load_evidence, matches_input, physics_key,
    report_scope, target_planes,
)

_REQUEST = {"array", "project", "artifact", "run", "frames", "groups", "plane", "checks", "record",
            "mode", "budget", "reference_cost", "assumptions"}
_CHECK = {"id", "kind", "plane", "crossing", "counted", "select", "view", "options", "test", "via"}
_SAMPLED = {"flux", "paths", "spot", "focus", "views", "chart"}
_DETAILS = ("none", "summary", "crossings", "events")


def normalize(request):
    if not isinstance(request, dict):
        raise ValueError("expected an observation request object")
    bad = set(request) - _REQUEST
    if bad:
        raise ValueError(f"unknown request keys {sorted(bad)}")
    if request.get("mode", "minimal") not in {"minimal", "read_only"}:
        raise ValueError("mode must be minimal or read_only")
    if "array" in request and "project" in request:
        raise ValueError("choose one physical input, array or project")
    if "artifact" in request and "run" in request:
        raise ValueError("choose one evidence input, artifact or run")
    checks = request.get("checks", [])
    if not isinstance(checks, list):
        raise ValueError("checks must be a list")
    valid, invalid = {}, {}
    for i, raw in enumerate(checks):
        item: Any = {"kind": raw} if isinstance(raw, str) else raw
        if not isinstance(item, dict):
            item = {}
        kind = item.get("kind")
        name = item.get("id", kind)
        if not isinstance(name, str) or not name.strip():
            name = f"check_{i}"
        if name in valid or name in invalid:
            raise ValueError(f"duplicate check id {name!r}, give repeated checks distinct ids")
        try:
            if not isinstance(kind, str) or kind not in _OPERATIONS:
                raise ValueError(f"unknown observation operation {kind!r}")
            allowed = _CHECK if kind in _SAMPLED else {"id", "kind", "test", "options"}
            if kind in {"power", "records"}:
                allowed = allowed | {"plane"}
            if set(item) - allowed:
                raise ValueError(f"unsupported keys for {kind}: {sorted(set(item) - allowed)}")
            if item.get("crossing", "all") not in ("all", "first", "last"):
                raise ValueError("crossing must be all, first or last")
            if not isinstance(item.get("counted", True), bool):
                raise ValueError("counted must be boolean")
            for key in ("options", "select", "view"):
                if key in item and not isinstance(item[key], dict):
                    raise ValueError(f"{key} must be an object")
            if item.get("counted") is True and item.get("select", {}).get("counted") is False:
                raise ValueError("counted=true conflicts with select.counted=false")
            if "via" in item:
                via = item["via"]
                if (not isinstance(via, dict) or not isinstance(via.get("plane"), str)
                        or set(via) - {"plane", "crossing", "counted", "select", "view"}):
                    raise ValueError("via needs a preceding plane ID and optional crossing, counted, select or view")
                _, errors = normalize({"checks": [{"kind": "flux", **via}]})
                if errors:
                    raise ValueError(f"via: {errors['flux']['reason']}")
            if kind == "power":
                opt = item.get("options", {})
                if set(opt) - {"bounds"} or not isinstance(opt.get("bounds", False), bool):
                    raise ValueError("power accepts an optional boolean bounds")
            if item.get("options") and kind in {"ledger", "records", "flux"}:
                raise ValueError(f"{kind} takes no options")
            valid[name] = dict(item)
        except ValueError as exc:
            invalid[name] = {"status": "invalid", "reason": str(exc)}
    return valid, invalid


def trace_passes(project):
    """The Engine first solves the common excitation for all derived emitters, if present."""
    return 1 + int(any((c.get("source_model") or {}).get("model_kind") in {"FLUORESCENCE", "RAMAN"}
                       for c in project.get("components", ())))


def launch_count(project):
    """Positions are shared across spectral lines. Ordinary emitters run again in an excitation pass."""
    samples = spectral = excitation_samples = excitation_spectral = 0
    passes = trace_passes(project)
    known = True
    for component in project.get("components", []):
        model = component.get("source_model") or {}
        kind = model.get("model_kind")
        count = (model.get("sampling") or model.get("ray_sampling") or {}).get("sample_count")
        if count is not None:
            if type(count) is not int or count < 1:
                raise ValueError("invalid sample_count in source_model")
            spectra = model.get("spectral_lines") or model.get("emission_lines") or model.get("raman_lines")
            launches = count * (len(spectra) if spectra else 1)
            samples += count
            spectral += launches
            if passes > 1 and kind not in {"FLUORESCENCE", "RAMAN"}:
                excitation_samples += count
                excitation_spectral += launches
        elif kind in ("EXTENDED_EMITTER", "SAMPLED_INTENSITY", "SAMPLED_FIELD", "SPECKLE", "FLUORESCENCE", "RAMAN"):
            known = False
    return {"samples": samples + excitation_samples, "spectral_launches": spectral + excitation_spectral,
            "count_known": known, "trace_passes": passes, "excitation_samples": excitation_samples,
            "excitation_spectral_launches": excitation_spectral}


def requires_history(item, frames):
    kind = item["kind"]
    options, select = item.get("options", {}), item.get("select", {})
    if "via" in item or item.get("crossing", "all") != "all":
        return True
    if set(select) - {"source_ids", "wavelength_nm", "region_mm", "missing", "projected_region",
                      "observation_ids", "sample_indices", "spectral_indices", "counted"}:
        return True
    if kind in ("spot", "focus"):
        absolute = any(k in options for k in ("target_mm", "target_uv_mm", "targets"))
        return options.get("group_by_origin") or (not absolute and bool(options.get("board", frames.get("board"))))
    if kind == "chart":
        return options.get("pattern", "white") not in ("white", "black") or bool(options.get("layers"))
    return kind == "paths" or (kind == "views" and bool(options.get("main_classes")))


def _record(request, checks, frames):
    raw = request.get("record", {})
    raw = {"detail": raw} if isinstance(raw, str) else raw
    if not isinstance(raw, dict) or set(raw) - {"detail", "representatives", "max_paths"}:
        raise ValueError("record takes detail, representatives and max_paths")
    detail = raw.get("detail", "auto")
    if detail == "auto":
        full = any(requires_history(c, frames) for c in checks.values())
        count = any(c["kind"] == "records" for c in checks.values()) or raw.get("representatives")
        detail = "crossings" if full else "summary" if count else "none"
    if detail not in _DETAILS:
        raise ValueError(f"unknown history detail {detail!r}")
    for key in ("representatives", "max_paths"):
        if key in raw and (type(raw[key]) is not int or raw[key] < 0):
            raise ValueError(f"record.{key} must be a nonnegative integer")
    policy = {**raw, "detail": detail}
    if detail in ("crossings", "events") and "max_crossings" in request.get("budget", {}):
        policy["max_crossings"] = request["budget"]["max_crossings"]
    return policy


def _default_plane(request, planes, targets, preferred):
    if "plane" in request:
        return request["plane"]
    if len(targets) == 1:
        return targets[0]
    if preferred:
        return preferred
    return planes[0] if len(planes) == 1 else None


def _valid_groups(groups):
    def name(value):
        return isinstance(value, str) and bool(value.strip())

    return isinstance(groups, dict) and all(
        name(key) and isinstance(ids, (list, tuple)) and all(map(name, ids)) for key, ids in groups.items()
    )


def _uses_groups(item):
    return (item["kind"] in ("records", "paths") or ("via" in item and _uses_groups(dict(item["via"], kind="flux")))
            or bool(item.get("options", {}).get("main_classes"))
            or bool(item.get("options", {}).get("layers"))
            or bool(set(item.get("select", {})) & {"classes", "groups", "orders", "axes", "sequence"}))


def _cacheable(project):
    # Automatically reuse only self-contained inputs. User-supplied artifacts remain available for other projects.
    if not project or any("custom_part" not in c for c in project.get("components", [])):
        return False

    def external(value):
        if isinstance(value, dict):
            return any((k.startswith("catalog_") and v) or external(v) for k, v in value.items())
        if isinstance(value, list):
            return any(external(v) for v in value)
        return value == "FILE"

    return not external(project)


@dataclass
class Input:
    request: dict
    checks: dict
    errors: dict
    project: dict | None = None
    frames: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    generated_groups: bool = False
    estimate: dict = field(default_factory=dict)
    planes: list = field(default_factory=list)
    outputs: list = field(default_factory=list)
    recording: dict = field(default_factory=dict)
    evidence: dict | None = None
    input_key: str | None = None
    cache_key: str | None = None
    cache_file: Path | None = None
    memory_cache: ObservationCache | None = None
    project_path: Path | None = None
    source: str = "none"
    currentness: str = "unverified"
    notes: list = field(default_factory=list)

    @property
    def live(self):
        return bool(self.outputs and self.project is not None and self.evidence is None
                    and self.request.get("mode") != "read_only" and not {"artifact", "run"} & self.request.keys())

    def _cache(self, directory, all_planes):
        if not directory or not self.project or not self.outputs or self.evidence is not None:
            return
        if not _cacheable(self.project):
            self.notes.append("automatic cache skipped for inputs with potential external dependencies")
            return
        from os_optics.manifest import engine_build_id

        fixed = {"schema": SCHEMA, "projection": 2, "physics": self.input_key, "engine_build_id": engine_build_id(),
                 "surface_groups": self.groups}
        requested = self.recording["detail"]
        supersets = [self.outputs]
        if self.outputs == ["power_ledger"]:
            supersets.append(["power_ledger", "readings"])
        for extra in ("power_ledger", "plane_bounds"):
            supersets += [sorted([*o, extra]) for o in supersets if extra not in o and "readings" in o]
        # Probe exact selection, then the last memory entry or all planes. Never scan unrelated disk entries.
        more = directory.planes if isinstance(directory, ObservationCache) else sorted(all_planes)
        scopes = [self.planes, more] if set(self.planes) < set(more) else [self.planes]
        for planes, outputs in ((p, o) for p in scopes for o in supersets):
            for detail in _DETAILS[_DETAILS.index(requested):]:
                policy = {**self.recording, "detail": detail}
                key = digest({**fixed, "planes": planes, "recording": policy, "outputs": outputs})
                self.memory_cache = directory if isinstance(directory, ObservationCache) else None
                path = None if self.memory_cache else Path(directory) / f"{key}.json"
                if self.cache_key is None:
                    self.cache_key, self.cache_file = key, path
                try:
                    if self.memory_cache:
                        evidence = self.memory_cache.get(key)
                        if evidence is None:
                            continue
                    elif path and path.is_file():
                        evidence = load_evidence(path)
                    else:
                        continue
                    if (evidence["cache_key"] != key or evidence["identity"]["physics_key"] != self.input_key
                            or evidence["identity"]["engine_build_id"] != fixed["engine_build_id"]):
                        raise ValueError("identity mismatch")
                except (OSError, KeyError, ValueError, TypeError) as exc:
                    self.notes.append(f"unusable cache entry {key}: {exc}")
                    continue
                self.cache_key, self.cache_file = key, path
                self.source, self.evidence = "cache", evidence
                return

    def prepare(self, cache_dir):
        """Prepare only the inputs a selected operation uses. Never trace here."""
        req = self.request
        if not self.checks:
            return
        need_data = any(c["kind"] != "placement" for c in self.checks.values())
        if "array" in req:
            if need_data:
                from .arrays import build_array

                model = build_array(req["array"])
                self.project, self.frames, self.groups = model["project"], model["frames"], model["groups"]
                self.generated_groups = True
                self.estimate["geometry"] = model.get("estimate", {})
                self.notes.extend(model.get("assumptions", ()))
            else:
                from .arrays import array_frames

                self.frames = array_frames(req["array"])
        if "project" in req and need_data:
            document = req["project"]
            if isinstance(document, (str, Path)):
                self.project_path = Path(document)
            self.project = _read(document)
        if "run" in req and need_data:
            self.evidence, self.source = from_run(req["run"]), "run"
        if "artifact" in req:
            self.evidence, self.source = load_evidence(req["artifact"]), "artifact"
        planes, targets = [], []
        if self.project is not None:
            self.input_key = physics_key(self.project)
            planes = [ob["observation_id"] for ob in self.project.get("observations", [])]
            targets = target_planes(self.project)
            self.estimate.update(launch_count(self.project))
        all_planes = planes
        if self.evidence is not None:
            evidence = self.evidence
            match = matches_input(evidence["identity"], self.project, self.input_key) if self.input_key else None
            if match is False:
                self.currentness = "historical"
                self.notes.append("evidence and supplied physical input differ, results refer to the saved snapshot")
                self.frames, self.groups = {}, {}
            elif match is True:
                self.currentness = "current" if _cacheable(self.project) else "unverified"
                try:
                    from os_optics.manifest import engine_build_id

                    same_build = evidence["identity"].get("engine_build_id") == engine_build_id()
                except ImportError:
                    same_build = False
                if not same_build:
                    self.currentness = "unverified"
                    self.notes.append("project matches, but this Engine build could not be matched to the snapshot")
            elif self.input_key:
                self.notes.append("could not verify a match to the supplied project, using the saved snapshot")
                self.frames, self.groups = {}, {}
            else:
                self.currentness = "saved_snapshot"
            planes = list(evidence["planes"])
            if match is not True:
                all_planes = evidence.get("all_plane_ids", planes)
                targets = evidence["target_planes"]
            self.frames = self.frames or evidence.get("frames", {})
            if not self.groups:
                self.generated_groups = evidence.get("generated_groups", False)
            self.groups = self.groups or evidence.get("groups", {})
        self.frames = {**self.frames, **req.get("frames", {})}
        if "groups" in req and req["groups"] != self.groups:
            self.generated_groups = False
        self.groups = req.get("groups", self.groups)
        if not _valid_groups(self.groups):
            reason = "groups must map role names to lists of physical surface IDs"
            self.notes.append(reason)
            self.groups = {}
            for key, item in list(self.checks.items()):
                if _uses_groups(item):
                    self.errors[key] = {"status": "invalid", "reason": reason}
                    del self.checks[key]
        if not need_data:
            return
        image = self.frames.get("image")
        default = _default_plane(req, all_planes, targets, image.get("id") if isinstance(image, dict) else None)
        selected = set()
        for key, item in list(self.checks.items()):
            if item["kind"] in ("placement", "ledger"):
                continue
            if item["kind"] == "records" and "plane" not in item and "plane" not in req:
                selected.update(planes)
                continue
            plane = item.get("plane", default)
            prior = item.get("via", {}).get("plane")
            if "via" in item and prior not in planes:
                self.errors[key] = {"status": "unavailable", "reason": "preceding plane not available",
                                    "requested_plane": prior, "available": planes}
                del self.checks[key]
            elif prior is not None and prior == plane:
                self.errors[key] = {"status": "invalid", "reason": "via must refer to a different plane"}
                del self.checks[key]
            elif not isinstance(plane, str) or plane not in planes:
                self.errors[key] = {"status": "unavailable", "reason": "select one existing plane by ID",
                                    "requested_plane": plane, "available": planes}
                del self.checks[key]
            else:
                item["plane"] = plane
                selected.add(plane)
                if prior is not None:
                    selected.add(prior)
        self.planes = sorted(selected)
        try:
            self.recording = _record(req, self.checks, self.frames)
        except ValueError as exc:
            # An invalid optional recorder cannot prevent independent native readings.
            self.recording = {"detail": "none"}
            self.notes.append(str(exc))
            for name, item in list(self.checks.items()):
                if item["kind"] == "records" or requires_history(item, self.frames):
                    self.errors[name] = {"status": "invalid", "reason": str(exc)}
                    del self.checks[name]
        kinds = {c["kind"] for c in self.checks.values()}
        if kinds - {"placement"}:
            self.outputs = ["readings"] if kinds - {"placement", "ledger"} else []
            if "ledger" in kinds:
                self.outputs.append("power_ledger")
            if any(c["kind"] == "power" and c.get("options", {}).get("bounds") for c in self.checks.values()):
                self.outputs.append("plane_bounds")
            self.outputs.sort()
        self._cache(cache_dir, all_planes)
        if self.evidence is not None:
            self.evidence = bind_reference(self.evidence, self.frames, self.groups, targets,
                                           generated_groups=self.generated_groups)
        if self.source == "cache":
            self.currentness = "current"
        if self.live:
            self.source = "evaluation"
        if self.project is not None and self.outputs:
            self._forecast()

    def _forecast(self):
        """Scale caller-supplied measurements. No platform-wide speed constant or profiling run."""
        reference = self.request.get("reference_cost") or {}
        work = self.estimate.get("spectral_launches")
        prev = reference.get("spectral_launches")
        seconds = reference.get("elapsed_s")
        self.estimate["elapsed_s"] = None
        if work and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0
                        for x in (prev, seconds)):
            self.estimate["elapsed_s"] = seconds * work / prev
            self.estimate["reference_peak_bytes"] = reference.get("peak_memory_bytes")
        self.estimate["basis"] = ("Declared emitter positions and lines. Time scales a supplied comparable measurement "
                                  "only. Branching, clipping, geometry, fixed costs and host speed can change it.")
        # Each native crossing carries 6 doubles (uv, direction, power), one index and a flag.
        self.estimate["column_payload_bytes_per_crossing"] = 6 * 8 + 8 + 1
        self.estimate["crossing_memory_note"] = "Excludes Python objects, optional events and serialization."

    def description(self):
        summary = {"source": self.source, "outputs": self.outputs, "record": self.recording,
                   "planes": self.planes, "checks": self.checks, "unavailable": self.errors,
                   "would_trace": self.live, "estimate": self.estimate, "budget": self.request.get("budget", {}),
                   "cache_key": self.cache_key, "notes": self.notes,
                   "save_scope": "selected readings only, never a complete run"}
        if self.evidence is not None:
            summary.update(saved_scope=report_scope(self.evidence), evidence_gaps=self._gaps())
        return summary

    def _gaps(self):
        """Describe known scope differences. Leave the decision to run a partial measurement to the caller."""
        evidence = self.evidence
        if evidence is None:
            return {}
        history = evidence.get("history") or {}
        selected = history.get("observation_ids", ())
        gaps = {}
        for name, c in self.checks.items():
            kind = c["kind"]
            pid = c.get("plane")
            plane = evidence["planes"].get(pid) or {}
            if kind == "ledger" and evidence.get("ledger") is None:
                gaps[name] = "power_ledger not computed"
            elif kind == "records" and (not history or (pid and pid not in selected)):
                gaps[name] = "no selected sample history"
            elif kind == "power" and c.get("options", {}).get("bounds") and not plane.get("bounds_computed"):
                gaps[name] = "power bounds not computed"
            elif kind in _SAMPLED:
                if not plane.get("lines") or not evidence.get("crossing_columns", True):
                    gaps[name] = "no sampled crossing columns"
                elif requires_history(c, self.frames):
                    if pid not in selected or (history.get("selection") or {}).get("detail") == "summary":
                        gaps[name] = "no crossing histories on the selected plane"
                    elif "via" in c and c["via"]["plane"] not in selected:
                        gaps[name] = "no history on the preceding plane"
                    elif history.get("crossings_truncated"):
                        gaps[name] = "crossing histories capped, check per-plane coverage"
        return gaps
