"""Read saved evidence without the Engine. Use real, catalog-free traces for the clipped train and pupil checks."""

import copy
import hashlib
import json
import math

import pytest

from os_optics_kit import cli
from os_optics_kit.optical_paths import OpticalPathError, optical_paths


FRAME = dict(origin=[5, 6, 7], x=[0, 0, 1], z=[0, 1, 0])
ARGS = dict(source="run-A/revision-2", state="nominal", frame=FRAME)


def path(pid, points, surfaces, opl, parent=None, end="DETECTED"):
    return dict(path_id=pid, parent_path_id=parent, source_id="s", spectral_index=0, wavelength_nm=500,
                termination=end, termination_surface_id=surfaces[-1],
                chief=dict(surface_ids=surfaces, points_mm=points, opl_mm=opl), pupil=dict(ray_count=0, rays=[]))


def beam(*paths):
    return dict(schema="opensci.ray_data", schema_version="2.0", length_unit="mm", frame="DESIGN",
                input_hash="from-engine", trace_hash="trace", status="TRACED", paths=list(paths))


def run(tmp_path, capsys, doc, *argv):
    source, out = tmp_path / "record.json", tmp_path / "paths.json"
    source.write_text(json.dumps(doc), encoding="utf-8")
    code = cli.main(["optical-paths", str(source), "--source", ARGS["source"], "--state", ARGS["state"],
                     "--frame", json.dumps(FRAME), "--out", str(out), *argv])
    captured = capsys.readouterr()
    assert json.loads(source.read_text(encoding="utf-8")) == doc
    if code:
        assert code == 4 and not captured.out and not out.exists()
        return json.loads(captured.err)["error"]
    assert not captured.err
    packet = json.loads(out.read_text(encoding="utf-8"))
    assert json.loads(captured.out)["coverage"]["delivered"] == len(packet["paths"])
    return packet


def test_return_to_same_beamsplitter_two_levels_and_grating(tmp_path, capsys):
    start, a, b, c, d = [0, 0, -2], [0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 2, 0]
    root = path("p", [start, a, b, a, c], [None, "BS", "M", "BS", "out"], [0, 2, 3, 4, 5])
    first = path("first", [a, c], ["BS", "G"], [2, 3], "p", "GRATING_ORDERS")
    grating = path("order", [c, d], ["G", "image"], [3, None], "first")
    back = path("back", [a, d], ["BS", "image"], [4, 6], "p")
    doc = beam(grating, first, root, back)
    packet = optical_paths(doc, **ARGS, terminations=["DETECTED"])
    assert run(tmp_path, capsys, doc, "--termination", "DETECTED") == packet
    assert packet["schema"] == "os-mech/polyline-set/1" and packet["units"] == "mm"
    assert packet["frame"] == FRAME and packet["source"] == ARGS["source"]
    paths = {row["id"]: row["vertices_mm"] for row in packet["paths"]}
    assert list(paths) == packet["path_ids"] == list(packet["metadata"]["rays"])
    assert paths == {"p/0": [start, a, b, a, c], "order/0": [start, a, c, d], "back/0": [start, a, b, a, d]}
    meta = packet["metadata"]
    assert meta["rays"]["order/0"]["ancestry"] == ["p", "first", "order"]
    assert meta["rays"]["back/0"]["surface_ids"] == [None, "BS", "M", "BS", "image"]
    assert meta["rays"]["order/0"]["sequence_complete"] is None
    assert meta["coverage"]["continuous_beam"] == "unchecked" and meta["coverage"]["by_reason"] == {"filtered_termination": 1}
    assert meta["state"] == "nominal" and meta["trace_hash"] == "trace"
    assert meta["record_sha256"] == hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert optical_paths(doc, **ARGS, join=False)["paths"][0]["vertices_mm"] == [c, d]
    first["chief"]["opl_mm"][0] = None
    revised = optical_paths(doc, **ARGS)
    assert revised["metadata"]["record_sha256"] != meta["record_sha256"]
    assert revised["metadata"]["coverage"]["by_reason"] == {"ambiguous_branch_point": 2}
    assert meta["rays"]["order/0"]["ancestry"] == ["p", "first", "order"]


def test_pupil_samples_stitch_by_ray_index_and_keep_rejections(tmp_path, capsys):
    root = path("p", [[0, 0, 0], [0, 0, 2]], [None, "S"], [0, 2])
    child = path("q", [[0, 0, 2], [0, 0, 4]], ["S", "O"], [2, 4], "p")
    for item, z in ((root, 0), (child, 2)):
        item["pupil"] = dict(ray_count=3, rays=[
            dict(ray_index=i, surface_ids=item["chief"]["surface_ids"], launch_offset=[i, 0], ring_index=0,
                 points_mm=[[i, 0, z], [i, 0, z + 2]], end="PATH_END") for i in (1, 2, 3)
        ])
    child["pupil"]["rays"].reverse()
    child["pupil"]["rays"][0]["points_mm"][0][0] += 1
    child["pupil"]["rays"][1].update(end="NOT_FOLLOWED", counted_with_chief=True, next_surface_id="other")
    doc = beam(root, child)
    packet = optical_paths(doc, **ARGS, ray_indices=[1, 2, 3], wavelengths_nm=[500], per_group=1)
    assert packet == run(tmp_path, capsys, doc, "--ray-index", "1", "--ray-index", "2", "--ray-index", "3",
                         "--wavelength-nm", "500", "--per-group", "1")
    assert packet["path_ids"] == ["p/2", "q/1"]
    assert packet["metadata"]["recorded_roots"] == 4
    assert packet["paths"][1]["vertices_mm"] == [[1, 0, 0], [1, 0, 2], [1, 0, 4]]
    excluded = {x["id"]: x for x in packet["metadata"]["excluded"]}
    assert excluded["q/3"]["reason"] == "disconnected_branch"
    assert excluded["q/2"]["reason"] == "not_followed" and excluded["q/2"]["counted_with_chief"]
    assert excluded["p/3"]["reason"] == "sampled_out"
    assert packet["metadata"]["coverage"]["eligible"] == 4
    for item in doc["paths"]:
        del item["pupil"]["rays"]
    doc["recording"] = "summary"
    packet = optical_paths(doc, **ARGS)
    assert packet["metadata"]["pupil_sampling"]["p"] == {"recorded": 0, "ray_count": 3}
    assert packet["path_ids"] == ["p/0", "q/0"]


def test_only_stitched_legs_must_agree_with_their_own_departures():
    start, a, b, c = [0, 0, -1], [0, 0, 0], [1, 0, 1], [1, 0, 2]
    z = [0, 0, 1]
    root = path("p", [start, a, b, c], [None, "A", "B", "C"], [0, 1, 2, 3])
    root["chief"]["directions"] = [z] * 4  # the A to B leg is inconsistent
    early = path("early", [a, [0, 2, 0]], ["A", "out"], [1, 3], "p")
    early["chief"]["directions"] = [[0, 1, 0]] * 2
    late = path("late", [b, c], ["B", "out"], [2, 3], "p")
    late["chief"]["directions"] = [z] * 2
    doc = beam(root, early, late)
    pkt = optical_paths(doc, **ARGS)
    assert pkt["path_ids"] == ["early/0"]
    assert pkt["metadata"]["rays"]["early/0"]["directions_checked"] == 2
    assert pkt["metadata"]["coverage"]["by_reason"] == {"direction_mismatch": 2}
    assert {r["segment"] for r in pkt["metadata"]["excluded"]} == {1}
    assert optical_paths(doc, **ARGS, join=False)["path_ids"] == ["early/0", "late/0"]


def test_physical_chief_flags_apply_only_to_joined_steps(tmp_path, capsys):
    start, a, b, c = [0, 0, -1], [0, 0, 0], [0, 0, 1], [0, 0, 2]
    root = path("p", [start, a, b], [None, "A", "B"], [0, 1, 2])
    early = path("early", [a, c], ["A", "out"], [1, 3], "p")
    late = path("late", [b, c], ["B", "out"], [2, 3], "p")
    beside = path("beside", [a, c], ["A", "out"], [1, 3], "p")
    beside.update(branch_kind="BESIDE", branch_surface_id="A")
    doc = dict(beam(root, early, late, beside), schema_version="2.1")
    for item in doc["paths"]:
        chief = item["chief"]
        chief["physical"] = [True] * len(chief["points_mm"])
        chief["directions"] = [[0, 0, 1]] * len(chief["points_mm"])
    root["chief"]["physical"][-1] = False
    beside["chief"]["physical"] = [False, False]
    pkt = optical_paths(doc, **ARGS)
    assert pkt == run(tmp_path, capsys, doc)
    assert pkt["path_ids"] == ["early/0"]
    assert pkt["metadata"]["rays"]["early/0"]["physical"] == [True, True, True]
    assert pkt["metadata"]["coverage"]["by_reason"] == {"nonphysical_chief": 3}
    assert {r["id"]: r["first_nonphysical_point"] for r in pkt["metadata"]["excluded"]} == {
        "p/0": 2, "late/0": 2, "beside/0": 1}
    assert optical_paths(doc, **ARGS, join=False)["path_ids"] == ["early/0", "late/0"]


@pytest.mark.parametrize("flags", [None, [True], [True, 1]])
def test_physical_chief_flags_cannot_be_missing_or_misaligned(flags):
    root = path("p", [[0, 0, 0], [0, 0, 1]], [None, "A"], [0, 1])
    if flags is not None:
        root["chief"]["physical"] = flags
    with pytest.raises(ValueError, match="physical flag"):
        optical_paths(dict(beam(root), schema_version="2.1"), **ARGS)


@pytest.mark.parametrize("offset, detected, stopped", [(0.6, 66, 31), (1.2, 25, 71)])
def test_shifted_stop_clips_individual_pupils_and_can_replace_the_chief(offset, detected, stopped, tmp_path, capsys):
    engine = pytest.importorskip("os_optics.local")
    import lens_export_fixtures as fx
    from os_optics.validation.ray_paths import ray_paths_document, validate_with_ray_paths

    stop = fx.component("STOP", "STOP", 0.0, role="aperture")
    stop["nominal_pose"]["position_mm"][0] = offset
    sensor = dict(fx.observation("image", 60.0, 50.0), absorbing=True)
    project = fx.project([fx.source(), stop], [fx.stop_model("STOP", "1", "4")], [sensor])
    _, trace = validate_with_ray_paths(engine.lower_project(project).request)
    doc = ray_paths_document(trace)
    packet = optical_paths(doc, **ARGS, terminations=["DETECTED"])
    assert len(packet["paths"]) == detected
    assert all(r["surface_ids"][-1] == "observation/image" for r in packet["metadata"]["rays"].values())
    clipped = [r for r in packet["metadata"]["excluded"] if r["reason"] == "filtered_termination"]
    assert len(clipped) == stopped
    assert all(r["termination"] == "STOPPED_AT_SURFACE" and r["termination_surface_id"] == "STOP/stop"
               and r["path_termination"] == "DETECTED" for r in clipped)
    if offset > 1:
        error = run(tmp_path, capsys, doc, "--ray-index", "0", "--observation-id", "image",
                    "--expected-surfaces", '["STOP/stop"]')
        assert error["code"] == "NO_OPTICAL_PATHS"
        chief = error["metadata"]["excluded"][0]
        assert chief["ray_index"] == 0 and chief["reason"] == "direction_mismatch"
        assert chief["direction_residual_mm"] > 0.64


def test_no_packet_for_empty_evidence(tmp_path, capsys):
    doc = beam(path("orphan", [[1, 0, 0], [1, 0, 1]], ["BS", "image"], [1, 2], "missing"),
               path("short", [[1, 0, 0], [1, 0, 2e-6]], [None, "image"], [0, 2e-6]))
    with pytest.raises(OpticalPathError) as error:
        optical_paths(doc, **ARGS)
    meta = error.value.metadata
    assert meta["coverage"]["by_reason"] == {"missing_parent_ray": 1, "degenerate_segment": 1}
    assert run(tmp_path, capsys, doc) == {"code": "NO_OPTICAL_PATHS", "metadata": meta, "message": str(error.value)}
    with pytest.raises(OpticalPathError) as error:
        optical_paths(dict(beam(), status="NOT_TRACED", message="stopped"), **ARGS)
    assert error.value.metadata["message"] == "stopped"


def test_invalid_evidence_fails_closed():
    p = path("p", [[0, 0, 0], [0, 0, 2]], [None, "S"], [0, 2])
    for bad in [dict(beam(p), frame="LOCAL"), dict(beam(p), length_unit="m"), beam(p, p),
                beam(dict(p, parent_path_id="p")), beam(dict(p, wavelength_nm=math.inf))]:
        with pytest.raises(ValueError):
            optical_paths(bad, **ARGS)
    for changes in [dict(frame=dict(FRAME, x=FRAME["z"])), dict(frame=dict(FRAME, origin=[True, 0, 0])),
                    dict(source=" "), dict(state=""), dict(per_group=True), dict(expected_surfaces=[])]:
        with pytest.raises(ValueError):
            optical_paths(beam(p), **{**ARGS, **changes})


def test_project_each_crossing_in_design_axes_without_bridging_planes(tmp_path, capsys):
    c = dict(sample_index=[1, 0], u_mm=[1, 2], v_mm=[4, 5], direction_u=[0.6, 0], direction_v=[0, 0],
             direction_n=[0.8, 1], counted=[True, False])
    light = dict(source_id="slit", spectral_index=2, wavelength_nm=510, sample_count=3, crossing_count=2,
                 counted_crossing_count=1, samples_traced=3, crossings=c)
    plane = dict(origin_mm=[0, 40, 24], u_axis=[-1, 0, 0], v_axis=[0, 0, 1], normal=[0, 1, 0], pose_frame="DESIGN")
    doc = dict(observations=[dict(observation_id="exit", sampled_light=[light], plane=plane)])
    spans = {"exit": [-4, 4]}
    pkt = optical_paths(doc, **ARGS, crossing_spans=spans)
    assert pkt == run(tmp_path, capsys, doc, "--crossing-spans", json.dumps(spans))
    assert pkt["paths"] == [dict(id="exit/0/0", vertices_mm=[[2, 36, 28], [-4, 44, 28]])]
    record = pkt["metadata"]["rays"]["exit/0/0"]
    assert record["sample_index"] == 1 and record["source_id"] == "slit" and record["spectral_index"] == 2
    assert record["counted"] and record["termination"] is None
    assert pkt["metadata"]["coverage"]["by_reason"] == {"not_counted": 1, "missing_crossing": 1}
    c["v_mm"].pop()
    with pytest.raises(ValueError, match="misaligned"):
        optical_paths(doc, **ARGS, crossing_spans=spans)


@pytest.mark.parametrize("sign", [-1, 1])
def test_absorption_uses_signed_time_and_device_frame_is_already_resolved(sign):
    plane = dict(origin_mm=[0, 40, 24], u_axis=[-1, 0, 0], v_axis=[0, 0, 1], normal=[0, 1, 0],
                 pose_frame="DEVICE_LOCAL", device_id="sensor", absorbing=True, absorbing_extent="ACTIVE_AREA")
    c = dict(sample_index=[0], u_mm=[1], v_mm=[4], direction_u=[0], direction_v=[0],
             direction_n=[sign], counted=[True])
    light = dict(source_id="slit", spectral_index=2, wavelength_nm=510, sample_count=1, crossing_count=1, crossings=c)
    doc = dict(observations=[dict(observation_id="die", sampled_light=[light], plane=plane)])
    with pytest.raises(OpticalPathError) as exc:
        optical_paths(doc, **ARGS, crossing_spans={"die": [-1, 1]})
    assert exc.value.metadata["coverage"]["by_reason"] == {"past_absorber": 1}
    pkt = optical_paths(doc, **ARGS, crossing_spans={"die": [0, -sign]})
    assert pkt["paths"][0]["vertices_mm"] == [[-1, 40 - sign, 28], [-1, 40, 28]]
    assert pkt["metadata"]["samples"][0]["pose_frame"] == "DEVICE_LOCAL"


def bench():
    import lens_export_fixtures as fx

    project = fx.project([fx.source(), fx.component("L", "L", 0.0)], [fx.biconvex("L")], [fx.observation("image", 60.0, 50.0)])
    project["system_aperture"] = dict(kind="ENTRANCE_PUPIL_DIAMETER", value=30.0, object_conjugate="INFINITE",
                                      entrance_pupil_z_mm=0.0, primary_wavelength_nm=587.5618)
    project["components"][0]["source_model"]["polarization"] = {"kind": "UNPOLARIZED"}
    return project


def test_real_pupil_separates_counted_bypass_clipping_and_polarizations(tmp_path, capsys):
    engine = pytest.importorskip("os_optics.local")
    project = bench()
    trace = engine.trace_system_pupil(project, source_id="SRC", pupil_coordinates=[[0, 0], [0.8, 0], [1, 0]])
    expected = ["L/S1", "L/S2"]
    packet = optical_paths(trace, **ARGS, project=project, observation_id="image", expected_surfaces=expected)
    project_file = tmp_path / "project.json"
    project_file.write_text(json.dumps(project), encoding="utf-8")
    assert packet == run(tmp_path, capsys, trace, "--project", str(project_file), "--observation-id", "image",
                         "--expected-surfaces", json.dumps(expected))
    meta = packet["metadata"]
    assert meta["coverage"]["counted_without_full_train"] == 2
    assert meta["recorded_launches"] == 3
    assert meta["coverage"]["records"] == 6 and len(meta["rays"]) == 2
    assert all(r["sequence_complete"] and r["counted"] and r["open_tail"] for r in meta["rays"].values())
    assert {r["sample_index"] for r in meta["rays"].values()} == {0}
    assert packet["paths"][0]["vertices_mm"][-1] == [0, 0, 60]
    assert {r["termination"] for r in meta["excluded"] if not r["counted"]} == {"CLIPPED"}
    assert {r["reason"] for r in meta["excluded"] if r["counted"]} == {"surface_sequence_mismatch"}
    # A change to the sibling's observation cannot grant or take away the original's count.
    other = copy.deepcopy(trace)
    other["rays"][0]["observations"][1]["counted"] = False
    one = optical_paths(other, **ARGS, observation_id="image", expected_surfaces=expected)
    assert one["path_ids"] == packet["path_ids"][:1]
    other["rays"][0]["observations"].pop()
    missing = optical_paths(other, **ARGS, observation_id="image", expected_surfaces=expected)
    assert missing["path_ids"] == one["path_ids"]
    assert missing["metadata"]["excluded"][0]["counted"] is None
    with pytest.raises(OpticalPathError):
        optical_paths(trace, **ARGS, observation_id="image", expected_surfaces=expected[::-1])


def test_direct_train_clips_before_recovery_and_retains_original_indices(tmp_path, capsys):
    pytest.importorskip("os_optics.local")
    project = bench()
    launch = dict(observation_id="image", wavelength_nm=587.5618, optical_axis=[0, 0, 1],
                  origins_mm=[[12, 0, -20], [2, 0, -20]], directions=[[0, 0, 1]] * 2)
    pkt = optical_paths(project, **ARGS, sequential=launch)
    launch_file = tmp_path / "launch.json"
    launch_file.write_text(json.dumps(launch), encoding="utf-8")
    assert pkt == run(tmp_path, capsys, project, "--sequential", "@" + str(launch_file))
    assert pkt["path_ids"] == ["launch/1"]
    assert pkt["paths"][0]["vertices_mm"][1][2] == pytest.approx(50 - math.sqrt(50**2 - 4))
    assert pkt["metadata"]["rays"]["launch/1"]["sequence_complete"]
    assert pkt["metadata"]["excluded"][0]["reason"] == "OUTSIDE_CLEAR_APERTURE"
    assert pkt["metadata"]["excluded"][0]["lost_at"] == 0
    assert pkt["metadata"]["project_binding"] == "traced"
