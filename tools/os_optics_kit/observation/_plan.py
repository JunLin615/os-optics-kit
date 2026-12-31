"""Select the smallest common evidence for independent, caller-selected measurements."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path

from .catalog import _OPERATIONS
from .evidence import SCHEMA, ObservationCache, _read, digest, from_run, load_evidence, physics_key, target_planes

_REQUEST = {"array", "project", "artifact", "run", "frames", "groups", "plane", "checks", "record",
            "mode", "budget", "reference_cost", "assumptions"}
_CHECK = {"id", "kind", "plane", "crossing", "counted", "select", "view", "options", "test"}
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
        item = {"kind": raw} if isinstance(raw, str) else raw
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
            if kind == "power":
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
            if item.get("options") and kind in {"power", "ledger", "records", "flux"}:
                raise ValueError(f"{kind} takes no options")
            valid[name] = dict(item)
        except ValueError as exc:
            invalid[name] = {"status": "invalid", "reason": str(exc)}
    return valid, invalid


def launch_count(project):
    """Declared positions are shared by the lines of one emitter."""
    samples = spectral = 0
    known = True
    for component in project.get("components", []):
        model = component.get("source_model") or {}
        count = (model.get("sampling") or {}).get("sample_count")
        if count is not None:
            if type(count) is not int or count < 1:
                raise ValueError("invalid sample_count in source_model")
            samples += count
            spectral += count * max(1, len(model.get("spectral_lines") or ()))
        elif model.get("model_kind") == "EXTENDED_EMITTER":
            known = False
    return samples, spectral, known


def requires_history(item, frames):
    kind = item["kind"]
    options, select = item.get("options", {}), item.get("select", {})
    if item.get("crossing", "all") != "all":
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
    policy = {**raw, "detail": detail}
    if detail in ("crossings", "events") and "max_crossings" in request.get("budget", {}):
        policy["max_crossings"] = request["budget"]["max_crossings"]
    return policy


def _default_plane(request, planes, targets, preferred):
    if "plane" in request:
        return request["plane"]
    available = set(planes)
    declared = available.intersection(targets)
    if len(declared) == 1:
        return next(iter(declared))
    if preferred in available:
        return preferred
    return next(iter(available)) if len(available) == 1 else None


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

    def _cache(self, directory):
        if not directory or not self.project or not self.outputs or self.evidence is not None:
            return
        if not _cacheable(self.project):
            self.notes.append("automatic cache skipped for inputs with potential external dependencies")
            return
        from os_optics.manifest import engine_build_id

        fixed = {"schema": SCHEMA, "physics": self.input_key, "engine_build_id": engine_build_id(),
                 "planes": self.planes, "surface_groups": self.groups}
        requested = self.recording["detail"]
        for outputs in (self.outputs, ["readings", "power_ledger"]) if len(self.outputs) == 1 else (self.outputs,):
            for detail in _DETAILS[_DETAILS.index(requested):]:
                policy = {**self.recording, "detail": detail}
                key = digest({**fixed, "recording": policy, "outputs": outputs})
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
            samples, spectral, known = launch_count(self.project)
            self.estimate.update(samples=samples, spectral_launches=spectral, count_known=known)
        if self.evidence is not None:
            evidence = self.evidence
            if self.input_key and evidence["identity"].get("physics_key") != self.input_key:
                self.currentness = "historical"
                self.notes.append("evidence and supplied physical input differ, results refer to the saved snapshot")
                self.frames, self.groups = {}, {}
            elif self.input_key:
                self.currentness = "current" if _cacheable(self.project) else "unverified"
            else:
                self.currentness = "saved_snapshot"
            planes, targets = list(evidence["planes"]), evidence["target_planes"]
            self.frames = self.frames or evidence.get("frames", {})
            self.groups = self.groups or evidence.get("groups", {})
        self.frames = {**self.frames, **req.get("frames", {})}
        self.groups = req.get("groups", self.groups)
        if not isinstance(self.groups, dict):
            raise ValueError("groups must map role names to lists of physical surface ids")
        if not need_data:
            return
        default = _default_plane(req, planes, targets, self.frames.get("image", {}).get("id"))
        selected = set()
        for key, item in list(self.checks.items()):
            if item["kind"] in ("placement", "ledger", "records"):
                continue
            plane = item.get("plane", default)
            if not isinstance(plane, str) or plane not in planes:
                self.errors[key] = {"status": "unavailable", "reason": "select one existing plane by ID",
                                    "requested_plane": plane, "available": planes}
                del self.checks[key]
            else:
                item["plane"] = plane
                selected.add(plane)
        if any(c["kind"] == "records" for c in self.checks.values()):
            if "plane" in req and req["plane"] not in planes:
                raise ValueError(f"unknown plane {req['plane']!r}")
            selected.update([req["plane"]] if "plane" in req else planes)
        self.planes = sorted(selected)
        kinds = {c["kind"] for c in self.checks.values()}
        if kinds - {"placement"}:
            self.outputs = ["readings"] if kinds - {"placement", "ledger"} else []
            if "ledger" in kinds:
                self.outputs.append("power_ledger")
        self.recording = _record(req, self.checks, self.frames)
        self._cache(cache_dir)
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
        if (work and all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (prev, seconds))):
            self.estimate["elapsed_s"] = seconds * work / prev
            self.estimate["reference_peak_bytes"] = reference.get("peak_memory_bytes")
        self.estimate["basis"] = ("Declared emitter positions and lines. Time scales a supplied comparable measurement "
                                  "only. Branching, clipping, geometry, fixed costs and host speed can change it.")
        # Each native crossing carries 6 doubles (uv, direction, power), one index and a flag.
        self.estimate["column_payload_bytes_per_crossing"] = 6 * 8 + 8 + 1
        self.estimate["crossing_memory_note"] = "Excludes Python objects, optional events and serialization."

    def description(self):
        return {"source": self.source, "outputs": self.outputs, "record": self.recording,
                "planes": self.planes, "checks": self.checks, "unavailable": self.errors,
                "would_trace": self.live, "estimate": self.estimate, "budget": self.request.get("budget", {}),
                "cache_key": self.cache_key, "notes": self.notes,
                "save_scope": "selected readings only, never a complete run"}
