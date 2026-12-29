"""A declared singlet, a sliding stray-light baffle and two socket screws."""

from __future__ import annotations

import json
import math
from pathlib import Path

# The optical axis runs along DESIGN +X and assembly +Z. Place the source at the
# assembly origin. Both the plate and the screws are modelled along their local +Z.
FRAME = dict(origin=[0, 0, 20], x=[0, 0, 1], z=[0, 1, 0])


def _pose(x: float) -> dict:
    return dict(position_mm=[x, 0, 0], quaternion_wxyz=[math.sqrt(0.5), 0, math.sqrt(0.5), 0])


def project() -> dict:
    """A catalog-free Ø20 singlet and a collimated beam at 532 nm."""
    band = dict(min_nm="500", max_nm="600", status="DESIGN_BASIS")
    material = dict(material_id="CROWN", display_name="Crown glass", valid_band_nm=band,
                    absorption_coefficient_per_mm="0", basis="Illustrative singlet at 532 nm",
                    dispersion=dict(kind="CONSTANT_INDEX", refractive_index="1.52"))
    source = dict(instance_id="beam", optical_role="source", nominal_pose=_pose(-20),
                  custom_part=dict(custom_part_key="beam", description="Green Gaussian beam"),
                  retained_dofs=[], selected_parameters=[],
                  source_model=dict(model_kind="GAUSSIAN_BEAM", m2=1, wavelength_nm=532,
                                    polarization=dict(kind="LINEAR", angle_deg=0), power_w=0.001,
                                    waist_position_mm=0, waist_radius_mm=4.2))
    lens = dict(instance_id="objective", optical_role="lens", optical_model_id="singlet",
                custom_part=dict(custom_part_key="objective", description="20 mm plano-aspheric lens"),
                nominal_pose=_pose(0), retained_dofs=[], selected_parameters=[])
    # Plano entrance and equal optical path exit to a focus 44 mm beyond the vertex.
    # For glass/air index ratio n, the exit has R = (1-n)f and K = -n².
    surfaces = [dict(surface_id=face, vertex_z_mm=z, radius_mm=radius, clear_radius_mm="9.5",
                     status="DECLARED", traced="TRANSMITTED")
                for face, z, radius in (("S1", "0", None), ("S2", "5", "-22.86172"))]
    surfaces[1]["conic"] = "-2.309136"
    prescription = dict(model_kind="SURFACE_SEQUENCE", model_version="2", fidelity="SURFACE_PRESCRIPTION",
                        status="DECLARED", surfaces=surfaces, media=["CROWN"], valid_band_nm=band,
                        edge_radius_mm="10", approximations=["EDGE_AS_OPAQUE_RIM", "GHOST_REFLECTIONS_NOT_TRACED",
                                                           "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION"])
    screen = dict(observation_id="image", pose=_pose(49), absorbing=True, medium="air",
                  aperture=dict(shape="circle", radius_mm=5, center_offset_mm=[0, 0], obstruction_radius_mm=0))
    return dict(schema="opensci.project", project_schema_version="2.0",
                environment=dict(air_model="EDLEN_1953_OPTICSTUDIO", pressure_pa="101325", temperature_c="20"),
                components=[source, lens], observations=[screen], targets=[], materials=[],
                optical_models=[dict(model_id="singlet", display_name="Ø20 asphere", model=prescription)],
                model_materials=[material])


def _frame(x: float, z: float) -> dict:
    return dict(origin=[x, 0, z], x=[1, 0, 0], z=[0, 0, 1])


def _design(*features: dict) -> dict:
    return dict(schema="os-mech/design/1", units="mm", features=list(features), result=features[-1]["id"])


def _cell() -> dict:
    # Clipped corners, a stepped bore behind the lens and two clearance holes.
    stock = dict(id="stock", op="extrude", z=-4, height=12,
                 profile=[[-16, -8], [-11, -13], [11, -13], [16, -8],
                          [16, 8], [11, 13], [-11, 13], [-16, 8]])
    aperture: dict[str, object] = dict(
        id="aperture", op="revolve",
        profile=[[0, -5], [11.5, -5], [10.1, -3.6], [10.1, 5],
                 [9, 5], [9, 7.4], [10.6, 9], [0, 9]])
    features: list[dict[str, object]] = [stock, aperture, dict(id="bored", op="cut", left="stock", right="aperture")]
    for hole, x in (("left", -13), ("right", 13)):
        tool = dict(id=hole, op="cylinder", radius=1.65, origin=[x, 0, -5], height=14)
        cut = dict(id=f"{hole}_cut", op="cut", left=features[-1]["id"], right=hole)
        features.extend([tool, cut])
    return _design(*features)


def _screw() -> dict:
    # Saved design from os-mech-kit run hardware_request.json. The hex socket
    # is modelled. Threads and edge breaks are omitted from this envelope.
    return _design(
        dict(id="solid", op="revolve", profile=[[0, -12], [1.5, -12], [1.5, 0], [2.75, 0], [2.75, 3], [0, 3]]),
        dict(id="recess", op="extrude", height=3, z=1.5,
             profile=[[1.4433756729740645, 0.0], [0.7216878364870324, 1.25], [-0.7216878364870319, 1.2500000000000002],
                      [-1.4433756729740645, 1.767625397874845e-16], [-0.7216878364870329, -1.2499999999999998],
                      [0.7216878364870324, -1.25]]),
        dict(id="screw", op="cut", left="solid", right="recess"),
    )


def _assembly(radius: float) -> dict:
    baffle = _design(dict(id="stop", op="revolve",
                          profile=[["$bore", 0], [11.6, 0], [12, 0.4], [12, 2], [11.6, 2.4], ["$bore", 2.4]]))
    baffle["parameters"] = dict(bore=radius)
    instances = [
        dict(id="cell", part="holder", frame=_frame(0, 20)),
        dict(id="bolt_L", part="M3", parent="cell", frame=_frame(-13, 8)),
        dict(id="bolt_R", part="M3", parent="cell", frame=_frame(13, 8)),
        dict(id="baffle", part="iris", parent="cell",
             joint=dict(type="prismatic", axis=[0, 0, 1], limits=[9, 22], value=13)),
    ]
    return dict(schema="os-mech/assembly/1", units="mm", instances=instances,
                parts=dict(holder=_cell(), M3=_screw(), iris=baffle))


def _scene(position: float) -> dict:
    checks: list[dict[str, object]] = [
        dict(id=f"gap_{part}", kind="clearance", left="baffle", right=part, minimum_mm=0.5)
        for part in ("cell", "bolt_L", "bolt_R")
    ]
    checks.extend(dict(id=f"travel_{bolt}", kind="path", left="baffle", right=bolt, minimum_mm=0.5,
                       start=dict(baffle=18), end=dict(baffle=position), segments=3, refine=3)
                  for bolt in ("bolt_L", "bolt_R"))
    return dict(frame=FRAME, roles={name: "obstacle" for name in ("cell", "bolt_L", "bolt_R", "baffle")},
                requirements=dict(schema="os-mech/assembly-requirements/1", units="mm", checks=checks),
                positions=dict(baffle=position), state="nominal")


def create_example(out: Path) -> None:
    """Write a new example with one shared run, two bore sizes and two static poses."""
    from os_optics.local import run_optical_project

    out.mkdir(parents=True)
    run_optical_project(project(), output_dir=out / "run")
    item = dict(kind="cap_screw", name="M3 fixture", source="Illustrative dimensions for the singlet cell",
                designation="M3x0.5", length_mm=12, head_mm=5.5, head_height_mm=3, socket_af_mm=2.5)
    request = dict(schema="os-mech-kit/request/1", units="mm", op="hardware", args=dict(item=item, socket_depth_mm=1.5))
    files = dict(before=_assembly(2.5), after=_assembly(5), scene=_scene(13), travel=_scene(10),
                 hardware_request=request)
    for name, data in files.items():
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
