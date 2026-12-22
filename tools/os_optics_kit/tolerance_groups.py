"""Optional physical error groups for tolerance studies.

Each group's own PCG64 stream produces dimensionless, bounded channels. Changing a limit, adding a group or
moving one in the spec leaves the other standard variates alone. The ordinary independent sampler is unchanged.
"""

from __future__ import annotations

import math
from statistics import NormalDist
import sys

from . import tolerance_binds, workflow_common as wc
from .study.parameters import quantity

VERSION = "physical-groups-v1"
CHANNELS = {"shared": ("value",), "radial": ("x", "y"), "surface_pv": ("quartic", "astig_0", "astig_45")}
DRAW_ORDER = "one PCG64 stream per (version, cohort, seed, physical group id), in sample id order"
ASSUMPTION = "physical groups are independent; channels and shared members follow the declared group distributions"
_NORMAL = NormalDist()


def _require(ok, message):
    if not ok:
        raise wc.WorkflowError("SPEC_INVALID", message)


def check_assessment_ops(items, *, code="SPEC_INVALID"):
    """Reject edits of the acceptance criteria or numerical budget, also inside compensation plans."""
    if isinstance(items, dict):
        action = items.get("op")
        if action in ("set_target", "add_target", "remove_target", "set_compute_budget"):
            raise wc.WorkflowError(code, f"physical tolerance studies cannot use {action}: "
                                   "keep targets and compute_budget fixed across samples")
        items = items.values()
    elif not isinstance(items, (list, tuple)):
        return
    for item in items:
        check_assessment_ops(item, code=code)


_TARGET_NUMBERS = ("minimum", "maximum", "target_value", "tolerance_abs", "tolerance_rel",
                   "wavelength_nm", "wavelength_nm_b")


def _assessment_target(target):
    if not isinstance(target, dict):
        return target
    # Project target bounds and wavelengths are floats. A metric parameter, however, may be a string.
    result = {key: value for key, value in target.items() if value is not None or key == "parameters"}
    for key in _TARGET_NUMBERS:
        value = result.get(key)
        if isinstance(value, str):
            try:
                number = float(value)
            except ValueError:
                continue
            if math.isfinite(number):
                result[key] = number
    parameters = result.setdefault("parameters", [])
    if isinstance(parameters, (list, tuple)) and all(isinstance(p, dict) for p in parameters):
        result["parameters"] = sorted(parameters, key=lambda p: str(p.get("key")))
    return wc.canonical_numbers(result)


def assessment_fields(project):
    """Project fields after the editor's numeric and default normalization, also usable offline.

    Compare their canonical JSON, since Python equality alone treats True as 1. Budget limits are strict integers.
    """
    targets = project.get("targets", [])
    if isinstance(targets, (list, tuple)):
        targets = [_assessment_target(item) for item in targets]
    budget = project.get("compute_budget")
    if isinstance(budget, dict):
        budget = {key: value for key, value in budget.items() if value is not None} or None
    return {"targets": targets, "compute_budget": budget}


def check_assessment(nominal, project, sample_id):
    """Compare the actual as-built Project as well. A custom builder need not use declarative ops."""
    if project is None:  # a refused request has no Project and is never evaluated
        return
    before, after = assessment_fields(nominal), assessment_fields(project)
    for key in before:
        if wc.canonical_json(before[key]) != wc.canonical_json(after[key]):
            raise wc.WorkflowError("SPEC_INVALID", f"physical sample {sample_id!r} changes {key} from nominal",
                                   sample_id=sample_id, field=key)


def _law(raw, label):
    _require(isinstance(raw, dict), f"{label}: give an explicit distribution")
    if raw == {"kind": "uniform"}:
        return raw.copy()
    _require(set(raw) == {"kind", "truncate_sigma"} and raw["kind"] == "normal",
             f"{label}: distribution must be uniform or normal with truncate_sigma")
    k = raw["truncate_sigma"]
    _require(isinstance(k, (int, float)) and not isinstance(k, bool) and 0 < k <= sys.float_info.max,
             f"{label}: truncate_sigma must be a positive finite number")
    _require(2 * _NORMAL.cdf(k) - 1 >= 1e-9, f"{label}: too little mass within truncate_sigma")
    return {"kind": "normal", "truncate_sigma": float(k)}


def normalize(raw_groups, parameters, *, cohort, zero_tolerance, base):
    """Validate an explicit partition. Every channel draws once per sample, even with several members."""
    _require(isinstance(raw_groups, list) and raw_groups, "physical_groups must be a nonempty list")
    by_name = {p["name"]: p for p in parameters}
    seen, members, groups = set(), set(), []
    for index, raw in enumerate(raw_groups):
        label = f"physical_groups[{index}]"
        _require(isinstance(raw, dict) and set(raw) == {"id", "kind", "limit", "distribution", "channels"},
                 f"{label}: expected id, kind, limit, distribution and channels")
        gid, kind = raw["id"], raw["kind"]
        _require(isinstance(gid, str) and gid.strip() and gid not in seen, f"{label}: expected a unique nonempty id")
        seen.add(gid)
        label = f"physical group {gid!r}"
        _require(isinstance(kind, str) and kind in CHANNELS, f"{label}: kind must be one of {list(CHANNELS)}")
        law = _law(raw["distribution"], label)
        raw_channels, channels = raw["channels"], {}
        _require(isinstance(raw_channels, dict) and set(raw_channels) == set(CHANNELS[kind]),
                 f"{label}: channels must be {list(CHANNELS[kind])}")
        for channel in CHANNELS[kind]:
            names = raw_channels[channel]
            _require(isinstance(names, list) and names, f"{label}.{channel} needs a nonempty parameter list")
            for name in names:
                _require(isinstance(name, str) and name in by_name and name not in members,
                         f"{label}: unknown or repeated parameter {name!r}")
                members.add(name)
            channels[channel] = sorted(names)
        units = {by_name[name]["unit"] for names in channels.values() for name in names}
        _require(len(units) == 1, f"{label}: all member units must match")
        unit = units.pop()
        limit = quantity(raw["limit"], unit, f"{label} limit")
        _require(math.isfinite(limit) and limit >= 0, f"{label}: the limit must be non-negative and finite")
        if zero_tolerance:
            limit = 0.0
        group = {"id": gid, "kind": kind, "distribution": law, "limit": limit, "unit": unit, "channels": channels}
        for channel, names in channels.items():
            for name in names:
                p = by_name[name]
                _require(math.isfinite(abs(p["nominal"]) + limit), f"{label}: {name!r} could overflow at the limit")
                p["distribution"] = {"kind": "physical", "group": gid, "group_kind": kind, "channel": channel,
                                     "law": law, "limit": limit, "bounds": [-limit, limit], "cohort": cohort}
                p["description"] = f"{gid} {kind} {channel} ({law['kind']}, limit {limit:.6g} {unit or '1'})"
        groups.append(group)
    missing = sorted(set(by_name) - members)
    _require(not missing, f"parameters missing from physical_groups: {missing}")
    groups.sort(key=lambda group: group["id"])
    bind_groups(groups, parameters, base)
    return groups


def bind_groups(groups, parameters, project):
    """Attach local error coordinates and templates to each channel's physical target."""
    by_name = {p["name"]: p for p in parameters}
    # Non-commuting edits (notably rigid rotations) must replay in the same order as the source.
    edit_order = {p["name"]: i for i, p in enumerate(parameters) if p["ops"]}
    for group in groups:
        mapping = {name: tolerance_binds.physical_mapping(by_name[name], project)
                   for names in group["channels"].values() for name in names}
        for name, member in mapping.items():
            if name in edit_order:
                member["edit_order"] = edit_order[name]
        group["mapping"] = mapping
    validate_mappings(groups, parameters)


def validate_mappings(groups, parameters, *, code="SPEC_INVALID"):
    """A physical field may be driven only once, including across groups and repeated channel members."""
    members = {name: member for group in groups for name, member in group["mapping"].items()}
    tolerance_binds.check_pose_writes(parameters, members, code=code)
    occupied = {}
    for group in groups:
        mapping = group["mapping"]
        # When the members have known bindings, each group describes complete vectors or complete surfaces.
        # Builders with no op templates can still supply their own channel semantics.
        targets = {}
        for channel, names in group["channels"].items():
            targets[channel] = set()
            for name in names:
                bind = mapping[name]["binds"]
                if bind is None:
                    continue
                field = bind["field"]
                family = None
                if group["kind"] == "radial" and field in (
                        tolerance_binds.TRANSLATION_FIELDS + tolerance_binds.ROTATION_FIELDS):
                    _require(field.endswith(f"_{channel}"), f"{name!r}: {field} conflicts with {channel} channel")
                    family = field[:-2]
                field_key = tuple(bind[k] for k in tolerance_binds.BIND_KEYS)
                _require(field_key not in occupied, f"parameters {occupied.get(field_key)!r} and {name!r} "
                         f"repeat physical field {field_key!r}")
                occupied[field_key] = name
                if group["kind"] == "shared":
                    continue
                target = (bind["element"], bind["surface"], family)
                _require(target not in targets[channel], f"physical group {group['id']!r}: "
                         f"duplicate {channel} channel for {target!r}")
                targets[channel].add(target)
        if all(m["binds"] is not None for m in mapping.values()):
            reference = next(iter(targets.values()))
            _require(all(t == reference for t in targets.values()),
                     f"physical group {group['id']!r}: channels must bind the same elements and surfaces")


def surface_pv(quartic, astig_0, astig_45):
    """Exact peak to valley on the unit pupil, t = r², z = 4q t(t-1) + t(a cos(2θ) + b sin(2θ))/2.

    At each t the two angular extrema differ by t hypot(a, b). Each resulting parabola only needs its
    endpoints and its stationary point. Reversing the sign of q only exchanges the high and low extrema.
    """
    q, a = abs(quartic), math.hypot(astig_0, astig_45) / 2
    if a >= 4 * q:
        return 2 * a
    return a + q * (1 + a / (4 * q)) ** 2


def magnitude(kind, values):
    if kind == "radial":
        return math.hypot(values["x"], values["y"])
    if kind == "surface_pv":
        return surface_pv(values["quartic"], values["astig_0"], values["astig_45"])
    return abs(values["value"])


def _standard(kind, law, uniforms):
    """One point in the unit interval, disk or three-mode PV body."""
    u = float(uniforms[0])
    k = law.get("truncate_sigma")
    if kind == "radial":
        # Isotropic normal conditioned on r <= k sigma, or a uniform disk (uniform area).
        r = math.sqrt(u) if k is None else math.sqrt(-2 * math.log1p(u * math.expm1(-0.5 * k * k))) / k
        theta = math.tau * float(uniforms[1])
        return {"x": r * math.cos(theta), "y": r * math.sin(theta)}
    if k is None:
        scalar = 2 * u - 1
    else:
        a, b = _NORMAL.cdf(-k), _NORMAL.cdf(k)
        p = min(math.nextafter(1.0, 0.0), max(math.nextafter(0.0, 1.0), a + (b - a) * u))
        scalar = max(-1.0, min(1.0, _NORMAL.inv_cdf(p) / k))
    if kind == "shared":
        return {"value": scalar}
    # Isotropic mode direction with one bounded amplitude, normalized by the combined PV.
    z, phi = 2 * float(uniforms[1]) - 1, math.tau * float(uniforms[2])
    r = math.sqrt(1 - z * z)
    direction = (z, r * math.cos(phi), r * math.sin(phi))
    scale = abs(scalar) / surface_pv(*direction)
    return {name: x * scale for name, x in zip(CHANNELS[kind], direction)}


def _streams(groups, count, seed, cohort):
    import numpy as np

    for g in groups:
        key = wc.canonical_digest([VERSION, cohort, seed, g["id"]])
        rng = np.random.Generator(np.random.PCG64(int(key, 16)))
        yield g, rng.random((count, len(CHANNELS[g["kind"]])))


def _standard_rows(groups, count, seed, cohort):
    streams = list(_streams(groups, count, seed, cohort))
    for i in range(count):
        yield f"s{i + 1:04d}", {g["id"]: _standard(g["kind"], g["distribution"], u[i]) for g, u in streams}


def draw_offsets(parameters, count, seed):
    """Convenience path for callers of draw_samples(parameters, count, seed)."""
    groups = {}
    for p in parameters:
        d = p["distribution"]
        groups[d["group"]] = {"id": d["group"], "kind": d["group_kind"], "distribution": d["law"]}
    cohort = parameters[0]["distribution"]["cohort"]
    result = []
    for sid, z in _standard_rows(groups.values(), count, seed, cohort):
        offsets = {}
        for p in parameters:
            d = p["distribution"]
            offsets[p["name"]] = z[d["group"]][d["channel"]] * d["limit"]
        result.append((sid, offsets))
    return result


def _error_basis(group):
    """A local error follows its element. Changing its nominal position alone keeps the error identical."""
    mapping = {name: {k: v for k, v in m.items() if k != "pose" or m["external_frame"]}
               for name, m in group["mapping"].items()}
    return {**group, "mapping": mapping}


def sampling_basis(normalized):
    return {"version": VERSION, "seed": normalized["seed"], "cohort": normalized.get("cohort", "development"),
            "zero_tolerance": normalized["zero_tolerance"], "groups": normalized["physical_groups"]}


def basis_digest(basis):
    return wc.canonical_digest({**basis, "groups": [_error_basis(g) for g in basis["groups"]]})


def sample_record(groups, basis_sha256, sample_id, standard):
    """Recover physical channels from a stored standard vector. No random draws or engine calls."""
    if not isinstance(standard, dict) or set(standard) != {g["id"] for g in groups}:
        raise ValueError(f"{sample_id}: missing or unexpected standard groups")
    offsets, amplitudes = {}, {}
    for group in groups:
        gid, kind, limit = group["id"], group["kind"], group["limit"]
        z = standard[gid]
        if (not isinstance(z, dict) or set(z) != set(CHANNELS[kind]) or
                not all(type(v) is float and math.isfinite(v) for v in z.values())):
            raise ValueError(f"{sample_id}: bad standard channels for {gid!r}")
        normal = magnitude(kind, z)
        if normal > 1.0 + 1e-12:
            raise ValueError(f"{sample_id}: {gid!r} outside its physical limit")
        amplitudes[gid] = normal * limit
        for channel, names in group["channels"].items():
            for name in names:
                offsets[name] = z[channel] * limit
    std_hash = wc.canonical_digest(standard)
    identity = wc.canonical_digest([basis_sha256, sample_id, std_hash, offsets])
    return {"sample_id": sample_id, "standard": standard, "offsets": offsets, "amplitudes": amplitudes,
            "standard_sha256": std_hash, "physical_sha256": identity}


def draw_physical_samples(normalized):
    """Draw one validated physical study. No Project edit or run; the returned samples include actual offsets."""
    import numpy as np

    if not normalized.get("physical_groups"):
        raise wc.WorkflowError("SPEC_INVALID", "physical sampling requires physical_groups")
    basis = sampling_basis(normalized)
    digest, count = basis_digest(basis), normalized["samples"]
    standard = _standard_rows(basis["groups"], count, basis["seed"], basis["cohort"])
    rows = [sample_record(basis["groups"], digest, sid, z) for sid, z in standard]
    return {**basis, "basis_sha256": digest, "numpy_version": np.__version__, "samples": rows}


def _coordinates(group):
    return {name: (member["pose"], member.get("reference_poses")) for name, member in group["mapping"].items()}


def compare_physical_samples(left, right):
    """Compare two validated physical sample sets. Report shared standard draws even for different budgets."""
    a, b = ({g["id"]: g for g in data["groups"]} for data in (left, right))
    common = sorted(a.keys() & b.keys())
    different_limits = [gid for gid in common if a[gid]["limit"] != b[gid]["limit"]]
    different_groups = [gid for gid in common
                        if _error_basis(a[gid]) != _error_basis({**b[gid], "limit": a[gid]["limit"]})]
    different_coordinates = [gid for gid in common if _coordinates(a[gid]) != _coordinates(b[gid])]
    x, y = ({s["sample_id"]: s for s in data["samples"]} for data in (left, right))
    both = sorted(x.keys() & y.keys())
    different_standard = [gid for gid in common if any(x[s]["standard"][gid] != y[s]["standard"][gid] for s in both)]
    mismatched_ids = sorted((x.keys() ^ y.keys()) | {
        sid for sid in both if x[sid]["physical_sha256"] != y[sid]["physical_sha256"]
        or x[sid]["offsets"] != y[sid]["offsets"] or x[sid]["standard"] != y[sid]["standard"]})
    metadata = [key for key in ("version", "numpy_version", "seed", "cohort", "zero_tolerance")
                if left[key] != right[key]]
    same_input = None
    if left.get("input_sha256") and right.get("input_sha256"):
        same_input = left["input_sha256"] == right["input_sha256"]
    pairable = (bool(common and both) and a.keys() == b.keys() and not metadata and not different_groups and
                not different_limits and not mismatched_ids and len(x) == len(left["samples"]) and
                len(y) == len(right["samples"]))
    return {"pairable": pairable, "common_groups": common, "only_left": sorted(a.keys() - b.keys()),
            "only_right": sorted(b.keys() - a.keys()), "different_limits": different_limits,
            "different_groups": different_groups, "different_coordinates": different_coordinates,
            "different_metadata": metadata, "mismatched_ids": mismatched_ids,
            "common_samples": len(both), "different_standard": different_standard,
            "all_z_exact": bool(common and both) and not different_standard,
            "same_input": same_input}
