"""Paired assemblies using independent, addressable, conditioned normal variates."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from ... import geometry3d as geo, tolerance_groups, workflow_common as wc
from ...design_scope import guard_delivery
from ...cad.lens_model import decimal_text
from ...delivery.native import physical_key
from .. import aggregate, compensation, holdout
from .prescription import PRESCRIPTION, dimensions, layout
from .profile import check_profile, require

BATCH = "os-optics-kit.assembly-table.v1"
DRAW = "os-optics-kit.conditioned-normal.v1"
ASSEMBLY = "os-optics-kit.assembly.v1"


def _table(profile: dict, namespace: str, name: str, seed: int, count: int) -> dict:
    check_profile(profile)
    require(namespace in (*profile["samples"], "search") and type(count) is int and count > 0
            and count == profile["samples"].get(namespace, count), "wrong batch namespace or size")
    require(isinstance(name, str) and name.strip() and type(seed) is int and seed >= 0, "invalid batch or seed")
    return {"schema": BATCH, "namespace": namespace, "name": name, "seed": seed, "count": count,
            "task": profile["task"], "profile_sha256": wc.canonical_digest(profile), "law": DRAW}


def batch(profile: dict, namespace: str, name: str, seed: int, *, count: int | None = None) -> dict:
    """Search has an explicit size. Development and validation take their sizes from the profile."""
    require(namespace != "sealed", "use a separate evaluator commitment for sealed draws")
    return _table(profile, namespace, name, seed, count if count is not None else profile["samples"].get(namespace, 0))


def commit_sealed(profile: dict, name: str, path: str | Path, excluded: list[int]) -> dict:
    """Evaluator-side, one shot. A commitment gives integrity, never workspace isolation."""
    guard_delivery("commit_sealed", evaluator_only=True)
    require(excluded and all(type(seed) is int and seed >= 0 for seed in excluded), "list earlier seeds")
    frozen = _table(profile, "sealed", name, 0, profile["samples"]["sealed"])
    del frozen["seed"]
    return holdout.commit_seed(path, excluded, lambda _: frozen)


def sealed_batch(profile: dict, document: dict, expected: str) -> dict:
    guard_delivery("sealed_batch", evaluator_only=True)
    require(isinstance(expected, str) and len(expected) == 64, "supply the previously saved commitment digest")
    frozen, seed, digest = holdout.verify_seed(document, expected)
    table = _table(profile, "sealed", frozen.get("name"), seed, profile["samples"]["sealed"])
    require({**frozen, "seed": seed} == table, "holdout profile or size changed")
    return {**table, "commitment_sha256": digest}


def verify_table(profile: dict, table: dict) -> None:
    normal = _table(profile, table["namespace"], table["name"], table["seed"], table["count"])
    if table["namespace"] == "sealed":
        seed = normal.pop("seed")
        normal = sealed_batch(profile, {"frozen": normal, "seed": seed, "commitment_sha256":
                                       table.get("commitment_sha256")}, table.get("commitment_sha256", ""))
    require(normal == table, "batch and profile differ")


def sample_id(table: dict, unit: int) -> str:
    require(type(unit) is int and 0 <= unit < table["count"], "unit outside batch")
    return wc.canonical_digest([DRAW, table["task"], table["namespace"], table["name"], table["seed"], unit])


def standard(sample: str, error: str, ordinal: int, member: int, axis: str) -> float:
    """Independent scalar conditional N(0,1) | abs(z) <= 3. Never clip tails or renormalize variance."""
    digest = wc.canonical_digest([sample, error, ordinal, member, axis])
    uniform = (int(digest[:13], 16) + 0.5) / (1 << 52)
    return 3 * tolerance_groups._standard("shared", {"truncate_sigma": 3}, [uniform])["value"]


def assemble(prescription: dict, table: dict | None = None, unit: int | None = None,
             *, ordinals: dict[str, int] | None = None) -> dict:
    """Propagate dimensional errors in a centered stack, then perturb each cemented group as one body.

    A slot map can leave holes across related prescriptions. Local surface and glass numbers always
    include planes and shared boundaries. Stop spacings use a separate address from group spacings.
    """
    guard_delivery("assemble")
    profile = check_profile(prescription["profile"])
    if "schema" in prescription:
        require(prescription["schema"] == PRESCRIPTION and
                prescription.get("settings_sha256") == wc.canonical_digest([profile, prescription["catalog"]]),
                "profile or catalog changed since import")
    project = deepcopy(prescription["project"])
    require(physical_key(project, prescription["catalog"]) == prescription["key"],
            "prescription changed since import")
    bodies, sensor = layout(project, temperature_c=profile["temperature_c"])
    order = [c["instance_id"] for c, _ in bodies]
    groups = [c["instance_id"] for c, m in bodies if "surfaces" in m]
    if ordinals is None:
        ordinals = {key: i for i, key in enumerate(groups, 1)}
    require(set(ordinals) == set(groups) and all(type(n) is int and n > 0 for n in ordinals.values())
            and [ordinals[k] for k in groups] == sorted(set(ordinals.values())), "use increasing object-side slots")
    if table is None:
        require(unit is None, "nominal has no unit")
        sample = "nominal"
    else:
        verify_table(profile, table)
        require(type(unit) is int, "provide a zero-based unit number")
        assert unit is not None
        sample = sample_id(table, unit)
    errors: list[dict] = []

    def delta(kind: str, ordinal: int, member: int = 0, axis: str = "z") -> float:
        z = standard(sample, kind, ordinal, member, axis)
        value = profile["sigma"][kind] * z
        errors.append({"error": kind, "ordinal": ordinal, "member": member, "axis": axis,
                       "standard": z, "delta": value})
        return value

    if table is not None:
        advance = 0.0
        for i, (component, model) in enumerate(bodies):
            pose = component["nominal_pose"]
            require(geo.frame(pose["quaternion_wxyz"])[2] == (0, 0, 1) and
                    pose["position_mm"][:2] == [0, 0], "paired errors require a centered starting stack")
            ordinal = ordinals.get(component["instance_id"], 0)
            position = pose["position_mm"]
            position[2] = aggregate.focus_command(position[2], advance)
            if ordinal:
                thickness = Decimal(0)
                for j, surface in enumerate(model["surfaces"], 1):
                    if "radius_mm" in surface:
                        r = Decimal(surface["radius_mm"])
                        error = Decimal(str(delta("radius_fraction", ordinal, j, "r")))
                        surface["radius_mm"] = decimal_text(r * (1 + error))
                    if j > 1:
                        thickness += Decimal(str(delta("thickness_mm", ordinal, j - 1)))
                        surface["vertex_z_mm"] = decimal_text(Decimal(surface["vertex_z_mm"]) + thickness)
                advance += float(thickness)
                for k, axis in enumerate("xy"):
                    position[k] += delta("decenter_mm", ordinal, axis=axis)
                    turn = geo.axis_angle(geo.frame([1, 0, 0, 0])[k], delta("tilt_rad", ordinal, axis=axis))
                    pose["quaternion_wxyz"] = geo.qmul(turn, pose["quaternion_wxyz"])
            if i + 1 < len(bodies):
                advance += delta("air_mm", ordinal)
        # Absolute detector datum, independent of all preceding length errors. Never draw a final air gap.
        xyz = sensor["pose"]["position_mm"]
        xyz[2] = aggregate.focus_command(xyz[2], delta("sensor_mm", 0))

    identity = {"schema": ASSEMBLY, "sample_id": sample, "unit": unit, "batch": table,
                "key": prescription["key"], "catalog": prescription["catalog"], "ordinals": ordinals,
                "order": order, "errors_sha256": wc.canonical_digest(errors),
                "profile_sha256": wc.canonical_digest(profile), "project_sha256": wc.canonical_digest(project),
                **dimensions(project, order=order)}
    return {**identity, "assembly_sha256": wc.canonical_digest(identity), "errors": errors,
            "project": project, "profile": profile}


def verify_assembly(assembly: dict) -> None:
    """Validate the saved draw, unshifted Project, physical datums and sample address as one record."""
    p, table, unit = check_profile(assembly["profile"]), assembly["batch"], assembly["unit"]
    if table is not None:
        verify_table(p, table)
        sample = sample_id(table, unit)
    else:
        require(unit is None and not assembly["errors"], "nominal cannot have a draw")
        sample = "nominal"
    identity = {k: v for k, v in assembly.items() if k not in ("project", "profile", "errors", "assembly_sha256")}
    require(identity["schema"] == ASSEMBLY and identity["sample_id"] == sample
            and wc.canonical_digest(identity) == assembly["assembly_sha256"]
            and wc.canonical_digest(p) == identity["profile_sha256"]
            and wc.canonical_digest(assembly["errors"]) == identity["errors_sha256"]
            and wc.canonical_digest(assembly["project"]) == identity["project_sha256"], "assembly changed")
    require(all(identity[k] == v for k, v in dimensions(assembly["project"], order=identity["order"]).items()),
            "assembly dimensions changed")


def shifted(assembly: dict, shift_mm: float) -> dict:
    """Translate only the observation, through the study compensator. Positive increases track length."""
    project = assembly["project"]
    if not shift_mm:
        return deepcopy(project)
    require(assembly["unit"] is not None, "nominal sensor is fixed")
    sensor = project["observations"][0]
    comp = {"name": "sensor", "unit": "mm", "nominal": 0,
            "ops": [{"op": "transform", "selector": {"ids": [sensor["observation_id"]]},
                     "translation_mm": [0, 0, "$value"]}]}
    doc = compensation.compensated_document(project, [comp], {"sensor": shift_mm})
    # Use the same decimal addition as the study travel limits, including at equality.
    z = aggregate.focus_command(sensor["pose"]["position_mm"][2], shift_mm)
    doc["observations"][0]["pose"]["position_mm"][2] = z
    return doc
