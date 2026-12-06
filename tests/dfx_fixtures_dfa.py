"""Fixtures of the DFA tests (``tests/test_dfx_dfa.py``): Projects whose optical bodies overlap, touch on the light path
or break a compound unit's envelope, a lens train along +X for assembly plans, a minimal mechanical document (one test
breadboard, synthetic ``OS-MECH-TEST`` data as in the Engine's own test fixtures) and synthetic optical-solid reports and
plan facts for the pure tests.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from tests import lens_export_fixtures as fx

#: local +Z -> design +X, local +Y -> design +Z: a lens train along +X at beam height (an assembly plan puts the
#: Project's design +Z along lab height).
BEAM_ALONG_X = [0.5, 0.5, 0.5, 0.5]


# --------------------------------------------------------------------------------------------- Projects

def _plano_convex(model_id: str, *, plane_first: bool) -> dict[str, Any]:
    """N-BK7 plano-convex R 40, centre thickness 4, Ø20: the plane first (S1) or last (S2)."""

    if plane_first:
        surfaces = [fx.surface("S1", "0", clear="9"), fx.surface("S2", "4", clear="9", radius="-40")]
    else:
        surfaces = [fx.surface("S1", "0", clear="9", radius="40"), fx.surface("S2", "4", clear="9")]
    return fx.sequence(model_id, "Plano-convex", surfaces, ["N-BK7"], edge="10")


def overlapping_project() -> dict[str, Any]:
    """Biconvex ``L1`` (z 0, centre thickness 5) and ``L2`` (z 3): their glass shares volume on the axis; ``L3``
    (z 30) clear of both."""

    components = [fx.source(), fx.component("L1", "L1", 0.0), fx.component("L2", "L2", 3.0),
                  fx.component("L3", "L3", 30.0)]
    return fx.project(components, [fx.biconvex("L1"), fx.biconvex("L2"), fx.biconvex("L3")],
                      [fx.observation("image", 80.0)])


def touching_project() -> dict[str, Any]:
    """Plano-convex ``A`` (plane back at z 4) and ``B`` (plane front at z 4): the two plane faces meet inside both
    clear apertures, where light crosses from one into the other."""

    components = [fx.source(), fx.component("A", "A", 0.0), fx.component("B", "B", 4.0)]
    return fx.project(components, [_plano_convex("A", plane_first=False), _plano_convex("B", plane_first=True)],
                      [fx.observation("image", 80.0)])


def short_envelope_project() -> dict[str, Any]:
    """``compound_project`` whose unit envelope ends at z 20: the doublet ``D2`` and both lenslet cells reach out."""

    document = fx.compound_project()
    unit = next(m for m in document["optical_models"] if m["model_id"] == "OBJ")
    unit["model"]["envelope"]["z_max_mm"] = "20"
    return document


def intruding_project() -> dict[str, Any]:
    """``compound_project`` with a thin meniscus ``L9`` (a component, not a member) placed inside the unit's envelope
    between ``D2`` and the lenslet array."""

    document = fx.compound_project()
    model = fx.meniscus("L9")
    model["model"]["surfaces"][0]["radius_mm"] = "300"
    model["model"]["surfaces"][1].update(radius_mm="600", vertex_z_mm="2")
    document["optical_models"].append(model)
    document["components"].append(fx.component("L9", "L9", 23.5))
    return document


def _along_x(component: dict[str, Any], x: float, z: float = 0.0) -> dict[str, Any]:
    out = copy.deepcopy(component)
    out["nominal_pose"] = {"position_mm": [x, 0.0, z], "quaternion_wxyz": list(BEAM_ALONG_X)}
    return out


def lens_train_x(*, l2_height_mm: float = 0.0) -> dict[str, Any]:
    """Biconvex ``L1`` (x 0) and plano-convex ``L2`` (x 40) on a beam along +X; ``l2_height_mm`` moves ``L2`` along
    design +Z (lab height in an assembly plan: a large negative value puts it below the board)."""

    source = _along_x(fx.source(), -20.0)
    observation = fx.observation("image", 0.0)
    observation["pose"] = {"position_mm": [120.0, 0.0, 0.0], "quaternion_wxyz": list(BEAM_ALONG_X)}
    components = [source, _along_x(fx.component("L1", "L1", 0.0), 0.0),
                  _along_x(fx.component("L2", "L2", 0.0), 40.0, l2_height_mm)]
    return fx.project(components, [fx.biconvex("L1"), fx.plano_convex_annulus("L2")], [observation])


# --------------------------------------------------------------------------------------------- mechanical document

#: One synthetic test breadboard and the policy of the Engine's test mechanical catalog (``OS-MECH-TEST-*``): enough
#: for a plan of customer-owned (declared) lenses, which need no mount.
MECHANICAL_BODY: dict[str, Any] = {
    "schema": "opensci.public_mechanical_catalog", "schema_version": "1.0", "publisher": "OPENSCI",
    "mechanical_version": "m1.0123456789ab", "frames": "opensci.mechanical_part_frames.v1",
    "identities": [{
        "basis": {"edge_offset_mm": "DATASHEET", "envelope": "DATASHEET", "pitch_mm": "DATASHEET",
                  "size_x_mm": "DATASHEET", "size_y_mm": "DATASHEET", "thickness_mm": "DATASHEET",
                  "thread": "DATASHEET"},
        "color_rgb": [0.15, 0.15, 0.16], "display_name": "Test breadboard 150 x 150 mm, M6, 25 mm grid",
        "display_name_zh_cn": "\u6d4b\u8bd5\u9762\u5305\u677f 150 x 150 mm, M6, 25 mm \u5b54\u8ddd",
        "edge_offset_mm": 12.5, "kind": "BREADBOARD", "opensci_sku": "OS-MECH-TEST-BREADBOARD-150X150-M6G25",
        "pitch_mm": 25, "profile": {"conservative_parameters": [], "kind": "SINGLE"}, "size_x_mm": 150,
        "size_y_mm": 150, "thickness_mm": 12.7, "thread": "M6",
        "visual": [{"finish": "DARK", "inner_radius_mm": 0, "kind": "BOX", "max_mm": [150, 150, 12.7],
                    "min_mm": [0, 0, 0]}]}],
    "policy": {"beam_clearance_mm": 0, "beam_height_step_mm": 0.5, "board_edge_margin_mm": 12.5,
               "diagnosis_max_geometry_checks": 400000, "fallback_clear_aperture_ratio": 0.85,
               "horizontal_tolerance": 1e-06, "inter_chain_clearance_mm": 0.5, "max_beam_branches": 16,
               "max_beam_height_mm": 400, "max_beam_points": 64, "max_chain_placements": 12000,
               "max_geometry_checks": 3000000, "max_layout_backtracks": 256, "max_lens_tilt_deg": 30,
               "max_mount_attempts": 64, "max_plate_tilt_deg": 30, "max_translations": 64, "min_beam_height_mm": 25,
               "oblique_beam_footprint_mm": 1, "oblique_glass_index": 1.4, "parallel_tolerance": 1e-09,
               "preferred_beam_height_mm": 125},
}


def mechanical_bytes() -> bytes:
    """``MECHANICAL_BODY`` sealed (its content digest) in its canonical bytes, as the Engine distributes one."""

    from os_optics.assembly_plan.mechanical.model import canonical_mechanical_bytes, seal_mechanical_document

    return canonical_mechanical_bytes(seal_mechanical_document(MECHANICAL_BODY))


def derive_plan(document: dict[str, Any], plan_dir: Path) -> Path:
    """An assembly plan of ``document`` written to ``plan_dir`` (``os-optics assembly plan derive`` with the test
    breadboard document); returns ``plan_dir``."""

    from os_optics.assembly_plan import derive_plan as derive

    derive(copy.deepcopy(document), out_dir=plan_dir, mechanical=[mechanical_bytes()])
    return plan_dir


def tree_digest(directory: Path) -> str:
    """The sha256 of every file's relative path and bytes under ``directory`` (sorted): equal exactly when nothing in
    the tree was added, removed or changed."""

    digest = hashlib.sha256()
    for path in sorted(p for p in Path(directory).rglob("*")):
        relative = path.relative_to(directory).as_posix()
        digest.update(relative.encode("utf-8") + b"\0")
        if path.is_file():
            digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def write(directory: Path, name: str, document: dict[str, Any]) -> Path:
    path = Path(directory) / name
    path.write_text(json.dumps(document, indent=1), encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------------- synthetic records

def issue(code: str, severity: str, instance_id: str, member_id: str | None = None, **extra: Any) -> dict[str, Any]:
    """One finding of an optical-solid report (``SolidIssue.as_dict()`` keys)."""

    out: dict[str, Any] = {"code": code, "severity": severity, "message": f"{code} test finding",
                           "instance_id": instance_id}
    if member_id is not None:
        out["member_id"] = member_id
    out.update(extra)
    return out


def solid_report(bodies: list[tuple[str, str | None]], issues: list[dict[str, Any]],
                 pairs_checked: int | None = None) -> dict[str, Any]:
    """An optical-solid report (``OpticalSolidsReport.as_dict()``) of ``bodies`` ((instance, member) ids); every pair
    checked unless ``pairs_checked`` says otherwise."""

    n = len(bodies)
    elements = [{"instance_id": i, "model_kind": "SURFACE_SEQUENCE", **({"member_id": m} if m else {})}
                for i, m in bodies]
    return {"schema": "opensci.optical_solids_report", "schema_version": "1.0",
            "status": "INVALID" if any(i["severity"] == "ERROR" for i in issues) else "VALID",
            "issues": issues, "elements": elements,
            "pairs_checked": n * (n - 1) // 2 if pairs_checked is None else pairs_checked}


def finding(code: str, item_ids: list[str] | tuple[str, ...] = (), severity: str = "ERROR", **details: Any) -> dict[str, Any]:
    """One recorded plan finding (``FindingV1`` JSON)."""

    return {"finding_id": f"f-{hashlib.sha256((code + ','.join(item_ids)).encode()).hexdigest()[:12]}", "code": code,
            "severity": severity, "item_ids": sorted(item_ids), "check": "PLAN_INTERFACES", "basis": "FACT",
            "message": f"{code} test finding", "details": details, "source": "CHECK"}


ITEMS = {"brd-1": {"role": "BREADBOARD", "design_instance_id": None, "identity": "OS_MECH",
                   "sku": "OS-MECH-TEST-BREADBOARD-150X150-M6G25"},
         "opt-1": {"role": "OPTIC", "design_instance_id": "L1", "identity": "OS_OPT", "sku": "OS-OPT-TEST-L1"},
         "mnt-1": {"role": "MOUNT", "design_instance_id": None, "identity": "OS_MECH", "sku": "OS-MECH-TEST-MOUNT"},
         "cmp-1": {"role": "COMPONENT", "design_instance_id": "SRC", "identity": "CUSTOMER_PART", "sku": None}}


def plan_facts(findings: list[dict[str, Any]], *, matches: bool | None = True, revision: int = 2) -> Any:
    """``dfa.PlanFacts`` of a synthetic revision holding ``findings`` (``matches``: the Project comparison)."""

    from os_optics_kit.dfx import dfa

    return dfa.PlanFacts(
        name="plan", plan_id="ap-0123456789abcdef", revision=revision, head=revision, content_digest="0" * 64,
        project_hash="a" * 64, design_intent="LAB_ASSEMBLY", optical_catalog_version="2026-12-03.1",
        mechanical=({"publisher": "OPENSCI", "mechanical_version": "m1.0123456789ab", "sha256": "b" * 64},),
        optics_run=None, checked_with={"checker_version": "0.15.0", "kernel_version": "1.0.0",
                                       "plan_checks_version": "1.1.0"},
        state="HAS_ERRORS", counts={"error": 0, "unknown": 0, "warning": 0, "info": 0}, findings=tuple(findings),
        items=dict(ITEMS), source_project_hash=None if matches is None else ("a" if matches else "c") * 64,
        project_matches=matches)
