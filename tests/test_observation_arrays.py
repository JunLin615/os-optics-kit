"""Finite arrays, including the distinction between a geometric reference and a traced receiver."""

from __future__ import annotations

from copy import deepcopy
import json
import math
import unittest

from os_optics_kit.geometry3d import add, cross, dot, rotate, scale, sub, unit
from os_optics_kit.observation.arrays import array_estimate, array_example, array_frames, build_array, mirror_point
from tests.workflow_fixtures import requires_engine


def _faces(built, name):
    member = built["members"][name]
    return built["face_sets"][member["face_set_id"]]


def _surface(built, name, label):
    part = built["members"][name]
    project = built["project"]
    tile = next(c for c in project["components"] if c["instance_id"] == part["instance_id"])
    models = {m["model_id"]: m["model"] for m in project["optical_models"]}
    model = models[tile["optical_model_id"]]["members"][0]["model_id"]
    return models[model]["surfaces"][part["surface_labels"].index(label)]


def _channel_probe(sid, watts, start, slopes):
    """Given entry coordinates at z=-0.5, aim a very small square emitter from z=-3."""
    return {"id": sid, "center_mm": [start[0] - 2.5*slopes[0], start[1] - 2.5*slopes[1], -3.],
            "normal": [*slopes, 1.], "sample_count": 16, "angular_law": "COLLIMATED", "power_w": watts}


def _probe_array():
    # Two equal and opposite transverse inclinations, one absorbed on the opaque film.
    return {"kind": "channels", "counts": [1, 1], "pitch_mm": 1.2, "opening_mm": .8, "depth_mm": 1.,
            "reflectance": [.8, .7], "back_reflectance": [.3, .2],
            "source": _channel_probe("POS", 1., [.2, .15], [.5, .4]),
            "additional_sources": [_channel_probe("NEG", 2., [-.2, .15], [-.5, .4]),
                                   _channel_probe("MASK", 1., [.45, .1], [0., 0.])],
            "image": {"center_mm": [0, 0, 1.2], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [4, 4]}}


class ArrayGeometry(unittest.TestCase):
    def assertVec(self, a, b, places=11):
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, places=places)

    def test_signed_pose_needs_no_lattice_or_source_model(self):
        spec = {"board": {"center_mm": [1, -2, 3], "normal": [1, 2, 3]},
                "source": {"center_mm": [-2, -4, -5], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [6, 4]},
                "image": {"id": "WINDOW", "center_mm": [0, 0, 20], "normal": [0, 0, 1]}}
        f = array_frames(spec)
        p, q, n = f["source"]["center_mm"], f["board"]["center_mm"], unit([1., 2., 3.])
        self.assertVec(f["reference"]["center_mm"], sub(p, scale(n, 2*dot(n, sub(p, q)))))
        self.assertVec(f["image"]["center_mm"], [0, 0, 20])
        self.assertEqual(f["image"]["id"], "WINDOW")
        self.assertVec(f["source"]["corners_mm"][0], [-5, -6, -5])
        for point, ref in zip(f["source"]["corners_mm"], f["reference"]["corners_mm"]):
            self.assertVec(ref, mirror_point(point, f["board"]))
            self.assertVec(point, mirror_point(ref, f["board"]))
        for plane in f.values():
            self.assertVec(cross(plane["u"], plane["v"]), plane["normal"])
        self.assertNotAlmostEqual(dot(f["reference"]["normal"], f["image"]["normal"]), 1.)

    def test_rigid_motion_moves_whole_setup_without_rotating_the_lattice_in_the_board(self):
        spec = array_example("layers")
        spec.update(azimuth_deg=17., baffles=[{"id": "BLOCK", "center_mm": [0, 0, 2], "size_mm": [1, 2]}])
        old = build_array(spec)
        q, shift = [.5, -.5, .5, .5], [4., -10., 8.]
        moved = build_array({**spec, "transform": {"position_mm": shift, "quaternion_wxyz": q}})
        for key, plane in old["frames"].items():
            transformed = moved["frames"][key]
            self.assertVec(transformed["center_mm"], add(shift, rotate(q, plane["center_mm"])))
            self.assertVec(transformed["normal"], rotate(q, plane["normal"]))
        for label, member in old["members"].items():
            self.assertVec(moved["members"][label]["u"], rotate(q, member["u"]))
            for face, new in zip(_faces(old, label), _faces(moved, label)):
                self.assertVec(new["normal"], rotate(q, face["normal"]))
                self.assertVec(new["center_offset_mm"], rotate(q, face["center_offset_mm"]))
        stop = moved["project"]["observations"][-1]
        self.assertTrue(stop["absorbing"])
        self.assertVec(stop["pose"]["position_mm"], add(shift, rotate(q, [0, 0, 2])))

    def test_example_windows_clear_the_array_and_no_thresholds_are_created(self):
        for kind in ("layers", "channels"):
            spec = array_example(kind)
            source_spec = deepcopy(spec)
            built = build_array(spec)
            self.assertEqual(spec, source_spec)
            self.assertEqual(built, json.loads(json.dumps(built, allow_nan=False)))
            self.assertEqual(built["project"]["targets"], [])
            self.assertNotIn("compute_budget", built["project"])
            self.assertEqual(len(built["project"]["observations"]), 1)
            f = built["frames"]
            low, high = f["board"]["z_range_mm"]
            self.assertLess(f["source"]["board_z_range_mm"][1], low)
            self.assertGreater(f["image"]["board_z_range_mm"][0], high)
            self.assertVec(f["image"]["center_mm"], f["reference"]["center_mm"])
            self.assertEqual(f["image"]["id"], built["project"]["observations"][0]["observation_id"])
            self.assertEqual(f["source"]["id"], built["project"]["components"][0]["instance_id"])

    def test_a_single_arbitrary_group_and_its_true_clipped_extent(self):
        spec = {"kind": "layers", "board": {"size_mm": [2, 2]}, "layers": [
            {"id": "Fold", "count": 1, "pitch_mm": .1, "depth_mm": .2, "z_mm": .4,
             "length_mm": 10, "azimuth_deg": 45, "reflectance": .8, "back_reflectance": .25}]}
        built = build_array(spec)
        self.assertEqual(built["clipped"], ["Fold[0]"])
        self.assertEqual(built["project"]["observations"], [])
        self.assertEqual(list(built["groups"]), ["Fold"])
        self.assertVec(built["frames"]["board"]["z_range_mm"], [.3, .5])
        plane = built["group_planes"]["Fold"]
        self.assertVec(plane["front_normal"], unit([-1., -1., 0.]))
        self.assertVec(plane["center_mm"], [0., 0., .4])
        surface = _surface(built, "Fold[0]", "Fold.both")
        self.assertVec(list(map(float, surface["clear_half_widths_mm"])), [math.sqrt(2), .1])
        self.assertEqual(surface["reflective_side"], "BOTH")
        self.assertNotEqual(surface["coating_id"], surface["back_coating_id"])
        face, = _faces(built, "Fold[0]")
        self.assertEqual(face["positive"]["reflectance"], .8)
        self.assertEqual(face["negative"]["reflectance"], .25)

    def test_a_million_cells_can_be_estimated_without_building_a_lattice(self):
        estimate = array_estimate({"kind": "channels", "counts": [1000, 1000]})
        self.assertEqual(estimate["requested_members"], 10**6)
        self.assertEqual(estimate["max_member_pairs"], 499999500000)
        self.assertEqual(estimate["tiles_at_full_utilization"], 3907)
        self.assertEqual(estimate["spectral_rays"], 0)

    def test_placement_alone_reports_nominal_sides_without_requiring_counts_or_a_coating(self):
        spec = {"kind": "channels", "azimuth_deg": 90., "board": {"normal": [0, 0, 1]}}
        x = array_frames(spec)["board"]["lattice"]["nominal_groups"]["X"]
        self.assertVec(x["front_normal"], [0., -1., 0.])
        self.assertEqual((x["front_action"], x["back_action"]), ("reflect", "absorb"))
        frames = array_frames({**spec, "reflectance": 1.1})
        self.assertIn("response_unavailable", frames["board"]["lattice"]["nominal_groups"]["X"])

    def test_large_array_preserves_cell_and_surface_identity_at_seams(self):
        spec = {"kind": "channels", "counts": [39, 44], "pitch_mm": 1.55, "opening_mm": 1.24, "depth_mm": 2.}
        built = build_array(spec)
        estimate = built["estimate"]
        self.assertEqual(estimate["member_count"], 39*44)
        self.assertEqual(estimate["clipped_count"], 0)
        self.assertLessEqual(estimate["largest_tile"], 256)
        self.assertGreater(estimate["tile_count"], 1)
        self.assertEqual(sum(a*b for a, b in (t["counts"] for t in built["tiles"])), 39*44)
        keys = set()
        for label, member in built["members"].items():
            i, j = map(int, label[2:-1].split(","))
            self.assertVec(member["center_mm"], [(i-19)*1.55, (j-21.5)*1.55, 0])
            self.assertFalse(keys.intersection(member["surface_ids"]))
            keys.update(member["surface_ids"])
        self.assertEqual(len(keys), estimate["physical_surfaces"])
        for axis in ("X", "Y"):
            self.assertEqual(len(built["groups"][axis]), 2*39*44)
            self.assertTrue(set(built["groups"][axis]).issubset(keys))
        for label in ("C[0,0]", "C[19,22]", "C[38,43]", *(t["first"] for t in built["tiles"])):
            entry = _surface(built, label, "entrance")
            outer = float(entry["clear_half_widths_mm"][0])
            opening = float(entry["holes"][0]["half_widths_mm"][0])
            self.assertAlmostEqual(outer-opening, .155)

    def test_override_and_retile_do_not_change_stable_names(self):
        s = array_example("channels")
        s.update(counts=[5, 5], overrides={"C[2,1]": {"opening_offset_mm": [.03, -.04],
                                                      "reflectance": [.25, .5]}})
        normal = build_array(s)
        retiled = build_array({**s, "tile_limit": 2})
        self.assertNotEqual(normal["tiles"], retiled["tiles"])
        self.assertEqual(normal["members"].keys(), retiled["members"].keys())
        for label in normal["members"]:
            self.assertEqual(_faces(normal, label), _faces(retiled, label))
        by_label = {face["role"]: face for face in _faces(normal, "C[2,1]")}
        self.assertEqual(by_label["X.front"]["positive"]["reflectance"], .25)
        self.assertEqual(by_label["Y.front"]["positive"]["reflectance"], .5)
        self.assertEqual(by_label["Y.back"]["positive"]["action"], "absorb")
        self.assertVec(by_label["X.front"]["center_offset_mm"], [.345, -.04, 0.])
        self.assertEqual(normal["group_planes"]["X"]["reflectance"], .95)
        self.assertVec(list(map(float, _surface(normal, "C[2,1]", "entrance")["holes"][0]["center_mm"])),
                       [.03, .04])

    def test_flush_cut_preserves_the_four_walls_without_a_coincident_stop(self):
        spec = {"kind": "channels", "counts": [1, 1], "pitch_mm": 1., "opening_mm": .8, "depth_mm": .5,
                "board": {"size_mm": [.8, .8]}}
        built = build_array(spec)
        self.assertEqual(built["clipped"], ["C[0,0]"])
        self.assertEqual(built["estimate"]["physical_surfaces"], 4)
        self.assertAlmostEqual(built["estimate"]["opening_area_mm2"], .64)
        self.assertEqual(built["members"]["C[0,0]"]["surface_labels"], ["Y.back", "X.front", "Y.front", "X.back"])

    def test_rotated_partial_opening_and_baffle_fallback(self):
        # Clip each corner of the .8 mm square by the 45-degree board. The four removed right
        # triangles have legs .8 - 1/sqrt(2), without an inscribed-circle approximation.
        spec = {"kind": "channels", "counts": [1, 1], "pitch_mm": 1., "opening_mm": .8, "depth_mm": 1.,
                "azimuth_deg": 45}
        built = build_array(spec)
        self.assertAlmostEqual(built["estimate"]["opening_area_mm2"], .64 - 2*(.8 - 1/math.sqrt(2))**2)
        self.assertEqual(built["estimate"]["physical_surfaces"], 16)
        self.assertEqual(built["estimate"]["extra_edge_baffles"], 4)
        extra = built["members"]["C[0,0]"]["edge_baffle_ids"]
        self.assertEqual(extra, [o["observation_id"] for o in built["project"]["observations"]])
        self.assertTrue(all(o["absorbing"] for o in built["project"]["observations"]))
        bare = build_array({**spec, "seal_edges": False})
        self.assertEqual(bare["estimate"]["extra_edge_baffles"], 0)
        self.assertEqual(bare["project"]["observations"], [])
        self.assertEqual(bare["estimate"]["opening_area_mm2"], built["estimate"]["opening_area_mm2"])

    def test_layer_labels_and_supplied_native_ids_survive_packing(self):
        spec = {"kind": "layers", "board": {"size_mm": [3, 3]},
                "layers": [{"id": "前镜组", "count": 3, "pitch_mm": 1, "depth_mm": .2, "width_mm": .02}],
                "source": {"id": "T0", "center_mm": [-1, -1, -3]},
                "image": {"id": "接收" * 64}, "overrides": {"前镜组[1]": {"reflectance": .1}}}
        built = build_array(spec)
        self.assertIn("前镜组", built["groups"])
        self.assertIn("前镜组[1]", built["members"])
        self.assertEqual(built["frames"]["source"]["id"], "T0")
        self.assertNotIn("T0", {t["instance_id"] for t in built["tiles"]})
        self.assertEqual(built["project"]["observations"][0]["observation_id"], "接收" * 64)
        with self.assertRaisesRegex(ValueError, "native id"):
            build_array({**spec, "image": {"id": "a/b"}})

    def test_user_layer_order_separate_from_in_plane_azimuth(self):
        s = array_example()
        s.update(order="YX", azimuth_deg=33, depth_mm=[.4, .8], separation_mm=1., offset_mm=[.05, -.1],
                 overrides={"X[4]": {"width_mm": .02, "reflectance": .48}})
        built = build_array(s)
        a, b = [built["group_planes"][k] for k in ("X", "Y")]
        self.assertAlmostEqual(dot(a["u"], b["u"]), 0.)
        self.assertEqual((a["z_mm"], b["z_mm"]), (.5, -.5))
        self.assertVec(built["frames"]["board"]["z_range_mm"], [-.9, .7])
        self.assertVec(built["frames"]["source"]["center_mm"], s["source"]["center_mm"])
        self.assertVec(built["members"]["X[4]"]["center_mm"], add(scale(a["u"], .05), [0., 0., .5]))
        self.assertTrue(any(face["positive"]["reflectance"] == .48 for face in _faces(built, "X[4]")))

    def test_spectrum_and_cell_map_count_launch_samples_separately(self):
        spec = array_example()
        spec["source"] = {"id": "Pattern", "center_mm": [1, 2, -8], "size_mm": [6., 4.],
                          "values": [[1., 0., 1.], [0., 1., 0.]], "sample_count": 32,
                          "angular_law": "UNIFORM_CONE", "cone_half_angle_deg": 10,
                          "spectral_lines": [{"wavelength_nm": 450+i*10, "power_w": 1e-6} for i in range(10)]}
        spec["image"] = None
        spec["monitors"] = [{"id": "M", "center_mm": [0, 0, 2], "acceptance_half_angle_deg": 15.}]
        spec["compute_budget"] = {"max_trace_steps": 123}
        built = build_array(spec)
        project = built["project"]
        self.assertEqual(built["estimate"]["source_samples"], 32)
        self.assertEqual(built["estimate"]["spectral_rays"], 320)
        self.assertEqual(array_estimate(spec)["spectral_rays"], 320)
        self.assertNotIn("image", built["frames"])
        self.assertEqual(project["observations"][0]["observation_id"], "M")
        self.assertEqual(project["compute_budget"], spec["compute_budget"])
        model = project["components"][0]["source_model"]
        self.assertEqual(model["intensity_map"]["grid"]["pitch_mm"], [2, 2])

    def test_invalid_inputs_are_not_silently_resized_or_ignored(self):
        base = array_example("channels")
        for patch in ({"counts": [2, 0]}, {"depth_mm": float("inf")}, {"opening_mm": .81}, {"opening_mm": -.3},
                      {"opening_offset_mm": [-.1, 0]}, {"reflectance": 1.2}, {"transmittance": .6},
                      {"tile_limit": 257}, {"overrides": {"C[0,9]": {}}}, {"board": {"normal": [0, 0, 0]}},
                      {"source": {"center_mm": [1, 1, 2], "sample_count": 12}},
                      {"source": {"center_mm": [1, 1, 2], "values": [[0., 0.]]}},
                      {"image": {"normal": [0, 1, 0], "up": [0, 1, 0]}}, {"pitch_mm_typo": 2}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                build_array({**base, **patch})
        with self.assertRaisesRegex(ValueError, "overlap"):
            build_array({**array_example(), "separation_mm": .1})
        with self.assertRaisesRegex(ValueError, "reciprocal"):
            build_array({**array_example(), "width_mm": 0., "reflectance": .1,
                         "transmittance": .8, "back_reflectance": .7})


@requires_engine
class NativeArrayTests(unittest.TestCase):
    def evaluate(self, built):
        from os_optics.local import evaluate_project

        ev = evaluate_project(built["project"], outputs=("readings",))
        native = {f"{comp.instance_id}/{face.surface_id}"
                  for comp in ev.request.project.components for face in comp.surfaces}
        self.assertEqual(native, {sid for cell in built["members"].values() for sid in cell["surface_ids"]})
        self.assertTrue(ev.result.outcome.execution.complete)
        plane, = ev.result.observations
        return {line.source_id: line for line in plane.sampled_light}

    def test_air_side_faces_and_mask_match_three_known_launch_sets(self):
        spec = _probe_array()
        shift = {"position_mm": [30, 12, 1], "quaternion_wxyz": [1, 2, 3, 4]}
        for updates in ({}, {"transform": shift}):
            lines = self.evaluate(build_array({**spec, **updates}))
            self.assertEqual(lines["MASK"].counted_crossing_count, 0)
            for name, sign, power in (("POS", 1, 1.*.8*.7), ("NEG", -1, 2.*.3*.7)):
                line = lines[name]
                self.assertEqual(line.counted_crossing_count, 16)
                self.assertAlmostEqual(line.power_W, power)
                # The x hit is 0.4 mm into the channel, y at 0.625. Continue to z=1.2 mm.
                expected = unit([-.5*sign, -.4, 1.])
                c = line.crossings
                for i in range(16):
                    self.assertAlmostEqual(c.u_mm[i], -.25*sign, delta=1e-4)
                    self.assertAlmostEqual(c.v_mm[i], -.03, delta=1e-4)
                    for actual, goal in zip((c.direction_u[i], c.direction_v[i], c.direction_n[i]), expected):
                        self.assertAlmostEqual(actual, goal, places=11)

    def test_reciprocal_sheet_can_reflect_and_transmit_on_both_sides(self):
        src = {"id": "A", "center_mm": [-1., 0., -2.], "normal": [.5, 0, 1],
               "sample_count": 16, "angular_law": "COLLIMATED", "power_w": 1.}
        spec = {"kind": "layers", "layers": [{"id": "Split", "count": 1, "pitch_mm": 1., "depth_mm": 1.,
                                             "reflectance": .25, "transmittance": .65}],
                "board": {"size_mm": [2, 3]}, "source": src,
                "additional_sources": [{**src, "id": "B", "center_mm": [1., 0., -2.], "normal": [-.5, 0., 1.]}],
                "image": {"center_mm": [0., 0., 1.], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [3, 3]}}
        lines = self.evaluate(build_array(spec))
        for key in ("A", "B"):
            self.assertEqual(lines[key].counted_crossing_count, 32)
            self.assertEqual(len(set(lines[key].crossings.sample_index)), 16)
            self.assertAlmostEqual(lines[key].power_W, .9)

    def test_rotated_corner_cut_is_an_actual_native_surface(self):
        layout = _probe_array()
        layout.update(counts=[3, 4], azimuth_deg=45)
        built = build_array(layout)
        self.assertTrue(built["clipped"])
        self.assertTrue(any("clear_shape" in face for model in built["project"]["optical_models"]
                            for face in model["model"].get("surfaces", [])))
        self.evaluate(built)

    def test_finite_slats_swap_the_two_best_axial_sections_when_reordered(self):
        # Aim independent directions at the middle (in depth) of the two front faces. Unfolding
        # each plane gives exact reference sections 2*z_layer - z_object for these center probes.
        # No claim about a Lambertian image or its throughput follows from this selected fan.
        obj = [-8., -9., -20.]
        pitch, width = .25, .001
        for spacing in (.64, -.64):
            zx, zy = -spacing/2, spacing/2
            emitters = []
            for i in (-3, 0, 3):
                for j in (-3, 0, 3):
                    sx = (i*pitch-width/2-obj[0])/(zx-obj[2])
                    sy = (j*pitch-width/2-obj[1])/(zy-obj[2])
                    emitters.append({"id": f"P{len(emitters)}", "center_mm": obj, "normal": [sx, sy, 1.],
                                     "angular_law": "COLLIMATED", "sample_count": 16})
            spec = {"kind": "layers", "counts": [13, 13], "pitch_mm": pitch, "width_mm": width, "depth_mm": .3,
                    "separation_mm": spacing, "source": emitters[0], "additional_sources": emitters[1:],
                    "image": {"center_mm": [0., 0., 4.], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [10, 10]}}
            lines = self.evaluate(build_array(spec))
            rays = [line.crossings for line in lines.values()]
            self.assertEqual(sum(sum(c.counted) for c in rays), 9*16)
            for axis, (coord, direction, z) in enumerate((("u_mm", "direction_u", zx), ("v_mm", "direction_v", zy))):
                samples = [(x-obj[axis], u/n) for c in rays
                           for x, u, n in zip(getattr(c, coord), getattr(c, direction), c.direction_n)]
                self.assertTrue(all(slope < 0. for _, slope in samples))
                best = 4.-sum(x*s for x, s in samples) / sum(s*s for _, s in samples)
                self.assertAlmostEqual(best, 2*z-obj[2], delta=2e-4)

    def test_nine_orders_retain_direction_power_and_logical_path_across_tiles(self):
        from os_optics import local

        if not hasattr(local, "SampleHistory"):
            self.skipTest("This Engine does not expose optional SampleHistory")
        orders = [(0, 0), (1, 0), (0, 1), (1, 1), (2, 0), (0, 2), (3, 1), (2, 2), (1, 3)]
        emitters = []
        for nx, ny in orders:
            # Cross the middle of a clear interval at the beginning of each 1 mm-deep layer.
            # Each slope moves by the requested number of clear widths per layer.
            sx = nx*.999 if nx else .08
            sy = ny*.999 if ny else .07
            emitters.append({"id": f"L{nx}{ny}", "center_mm": [.5-1.4*sx, .5-2.6*sy, -2.5],
                             "normal": [sx, sy, 1.], "sample_count": 16, "size_mm": [.0005, .0005],
                             "angular_law": "COLLIMATED", "power_w": .001, "seed": 7})
        layout = {"kind": "layers", "counts": [13, 13], "pitch_mm": 1., "width_mm": .001, "depth_mm": 1.,
                  "separation_mm": 1.2, "reflectance": .99, "source": emitters[0], "additional_sources": emitters[1:],
                  "image": {"center_mm": [0., 0., 2.5], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [30, 30]}}
        reference = {}
        for variant in ({}, {"tile_limit": 4, "transform": {"position_mm": [10., -9., 20.],
                                                             "quaternion_wxyz": [.5, .5, .5, .5]}}):
            built = build_array({**layout, **variant})
            options = local.SampleHistory(surface_groups=built["groups"], detail="events", representatives=0)
            data = local.evaluate_project(built["project"], sample_history=options).sample_history
            self.assertFalse(data["unmatched_surface_ids"])
            self.assertFalse(data["truncated"])
            self.assertFalse(data["trace_budget_reached"])
            logical = {sid: name for name, item in built["members"].items() for sid in item["surface_ids"]}
            rows = {}
            for row in data["crossings"]:
                key = row["source_id"], row["sample_index"]
                self.assertNotIn(key, rows)
                self.assertTrue(row["counted"] and row["history_complete"])
                nx, ny = map(int, key[0][1:])
                wanted = ["X"]*nx + ["Y"]*ny
                self.assertTrue(all(e["kind"] == "reflection" for e in row["events"]))
                self.assertEqual([e["groups"][0] for e in row["events"]], wanted)
                self.assertAlmostEqual(row["power_W"], .001/16*.99**(nx+ny), places=13)
                if not variant:
                    sx, sy, sz = row["launch_direction"]
                    for goal, actual in zip([(-1)**nx*sx, (-1)**ny*sy, sz], row["direction"]):
                        self.assertAlmostEqual(actual, goal, places=12)
                path = [logical[e["surface_id"]] for e in row["events"]]
                self.assertEqual([tag[0] for tag in path], wanted)
                rows[key] = path, [row[k] for k in ("u_mm", "v_mm", "direction_u", "direction_v", "direction_n")]
            self.assertEqual(len(rows), 16*len(orders))
            if not variant:
                reference = rows
            else:
                self.assertEqual(rows.keys(), reference.keys())
                for key, (path, values) in rows.items():
                    self.assertEqual(path, reference[key][0])
                    for a, b in zip(values, reference[key][1]):
                        self.assertAlmostEqual(a, b, places=11)
