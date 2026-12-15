"""The modulator tool: generic profiles, pattern sign conventions, quantization, .npy/PNG encoding and the CLI.

Profile listing runs without the engine; pattern arithmetic needs numpy; contract validation and the CLI pattern
command need the engine with the MODULATOR model."""

import hashlib
import io
import json
import math
from pathlib import Path
import struct
import unittest
import zlib

from os_optics_kit import cli
from os_optics_kit import modulator as M
from tests.workflow_fixtures import HAS_ENGINE, TempDir, invoke, requires_engine, requires_numpy

LCOS = {"mechanism": "LCOS_PHASE", "pixel_count": [8, 4], "pitch_mm": ["0.008", "0.008"]}
DMD = {"mechanism": "DMD_BINARY_TILT", "pixel_count": [8, 4], "pitch_mm": ["0.00756", "0.00756"]}
SMALL_LCOS_MODEL = {
    "model_kind": "MODULATOR", "model_version": "1", "mechanism": "LCOS_PHASE", "pixel_count": [16, 8],
    "pitch_mm": ["0.008", "0.008"], "fill_factor": "0.9555", "modulated_polarization_angle_deg": "0",
    "phase_responses": [{"kind": "LINEAR", "wavelength_nm": "532", "levels": 8, "stroke_rad": "6.283185307179586",
                         "data_kind": "ASSUMED"}],
    "status": "DECLARED",
}
SMALL_DMD_MODEL = {
    "model_kind": "MODULATOR", "model_version": "1", "mechanism": "DMD_BINARY_TILT", "pixel_count": [16, 8],
    "pitch_mm": ["0.00756", "0.00756"], "fill_factor": "0.92", "on_tilt_deg": "12", "off_tilt_deg": "-12",
    "tilt_axis_angle_deg": "45", "status": "DECLARED",
}
#: SHA-256 of the canonical .npy bytes of integer patterns (content pins: they change only with the pattern).
BLAZE_4_LEVELS_SHA256 = "d5e585f38f206b595f247a4230229ab95a9fc874005b7b860b6ccb079a098bc5"
CHECKERBOARD_2_SHA256 = "80146415a6b5384b0434372e2e6d6394910de3c19d08c0c332930212f36e1cfb"


def read_png(data):
    """(width, height, bits, rows) of a non-interlaced grayscale PNG with filter 0, decoded with the stdlib."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position, chunks = 8, {}
    while position < len(data):
        (length,) = struct.unpack(">I", data[position:position + 4])
        tag = data[position + 4:position + 8]
        chunks.setdefault(tag, b"")
        chunks[tag] += data[position + 8:position + 8 + length]
        position += 12 + length
    width, height, bits, color, _c, _f, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert (color, interlace) == (0, 0)
    raw = zlib.decompress(chunks[b"IDAT"])
    size = width * bits // 8
    rows = []
    for r in range(height):
        line = raw[r * (size + 1):(r + 1) * (size + 1)]
        assert line[0] == 0
        if bits == 16:
            rows.append(list(struct.unpack(f">{width}H", line[1:])))
        else:
            rows.append(list(line[1:]))
    return width, height, bits, rows


class ProfileTableTests(unittest.TestCase):
    """The profile table and its filters (no engine, no numpy)."""

    def test_required_templates_are_present(self):
        rows = {row["name"]: row for row in M.profiles()}
        lcos = rows["lcos-phase-1920x1200-8um"]
        self.assertEqual((lcos["mechanism"], lcos["pixel_count"], lcos["pitch_um"]), ("LCOS_PHASE", [1920, 1200],
                                                                                       [8.0, 8.0]))
        self.assertEqual(lcos["fill_factor"], 0.9555)
        self.assertEqual(lcos["wavelengths_nm"], [450.0, 532.0, 808.0])
        self.assertEqual(rows["lcos-phase-1920x1080-8um"]["pixel_count"], [1920, 1080])
        self.assertEqual(rows["lcos-phase-3840x2160-3.74um"]["pitch_um"], [3.74, 3.74])
        dmd = rows["dmd-1920x1080-7.56um"]
        self.assertEqual((dmd["mechanism"], dmd["pitch_um"], dmd["tilt_deg"], dmd["tilt_axis_angle_deg"]),
                         ("DMD_BINARY_TILT", [7.56, 7.56], [12.0, -12.0], 45.0))
        self.assertEqual(rows["dmd-1920x1080-10.8um"]["pitch_um"], [10.8, 10.8])

    def test_every_template_is_generic_and_records_its_assumptions(self):
        for name, entry in M.PROFILES.items():
            model = entry["model"]
            self.assertEqual(model["status"], "DECLARED", name)
            for response in model.get("phase_responses") or ():
                self.assertEqual(response["data_kind"], "ASSUMED", name)
                self.assertTrue(response["source"].startswith("os-optics-kit generic template"), name)
            fields = {item["field"] for item in entry["assumptions"]}
            self.assertIn("fill_factor", fields, name)
            unstated = "reflectance" if model["mechanism"] == "LCOS_PHASE" else "mirror_reflectance"
            self.assertIn(unstated, fields, name)
            self.assertNotIn(unstated, model, name)

    def test_filters(self):
        self.assertEqual([r["name"] for r in M.profiles(mechanism="DMD_BINARY_TILT")],
                         ["dmd-1920x1080-7.56um", "dmd-1920x1080-10.8um"])
        self.assertEqual([r["name"] for r in M.profiles(pitch_um=8)],
                         ["lcos-phase-1920x1200-8um", "lcos-phase-1920x1080-8um"])
        self.assertEqual([r["name"] for r in M.profiles(pitch_um=3.74)], ["lcos-phase-3840x2160-3.74um"])
        self.assertEqual([r["name"] for r in M.profiles(resolution="1920x1080", mechanism="LCOS_PHASE")],
                         ["lcos-phase-1920x1080-8um"])
        self.assertEqual(M.profiles(pitch_um=5.0), [])

    def test_wavelength_selects_the_response_at_or_nearest(self):
        rows = {row["name"]: row for row in M.profiles(wavelength_nm=532)}
        at = rows["lcos-phase-1920x1200-8um"]["response"]
        self.assertEqual((at["match"], at["wavelength_nm"], at["offset_nm"]), ("AT", 532.0, 0.0))
        near = M.profiles(wavelength_nm=780, pitch_um=8)[0]["response"]
        self.assertEqual((near["match"], near["wavelength_nm"], near["offset_nm"]), ("NEAREST", 808.0, 28.0))
        self.assertNotIn("response", rows["dmd-1920x1080-7.56um"])

    def test_profiles_command_without_engine_or_numpy(self):
        from tests.test_cli import run_blocked

        done = run_blocked(["os_optics", "numpy"], "modulator", "profiles", "--mechanism", "LCOS_PHASE",
                           "--wavelength-nm", "532")
        self.assertEqual(done.returncode, 0, done.stderr)
        document = json.loads(done.stdout)
        self.assertEqual((document["schema"], document["status"], document["count"]),
                         ("os-optics-kit.modulator-profiles", "COMPLETED", 3))

    def test_unknown_profile_and_bad_resolution_are_refused(self):
        code, out, err = invoke(M.main, ["profile", "no-such-device"])
        self.assertEqual((code, out), (4, None))
        self.assertEqual(json.loads(err)["error"]["code"], "PROFILE_UNKNOWN")
        code, _out, err = invoke(M.main, ["profiles", "--resolution", "1920by1200"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))

    def test_registered_command(self):
        self.assertEqual(cli.COMMANDS["modulator"][0], "modulator")


@requires_numpy
class PatternConventionTests(unittest.TestCase):
    """Sign and orientation conventions of the generated patterns (engine convention: row 0 at +Y, column 0 at -X)."""

    def test_blaze_rising_along_plus_x_increases_with_column(self):
        import numpy as np

        phase = M.generate("blaze", LCOS, period_px=4)
        self.assertTrue(np.all(np.diff(phase, axis=1) > 0))
        self.assertTrue(np.all(np.diff(phase, axis=0) == 0))
        np.testing.assert_allclose(phase[0, :4], [0, math.pi / 2, math.pi, 3 * math.pi / 2])
        reversed_ = M.generate("blaze", LCOS, period_px=4, sign=-1)
        self.assertTrue(np.all(np.diff(reversed_, axis=1) < 0))

    def test_blaze_rising_along_plus_y_increases_toward_row_zero(self):
        import numpy as np

        phase = M.generate("blaze", LCOS, period_px=4, angle_deg=90)
        self.assertTrue(np.all(np.diff(phase, axis=0) < 0))  # row index runs along -Y
        np.testing.assert_allclose(np.diff(phase, axis=1), 0, atol=1e-12)

    def test_vortex_winds_counterclockwise_seen_from_plus_z(self):
        import numpy as np

        grid = {**LCOS, "pixel_count": [5, 5]}
        phase = M.generate("vortex", grid, charge=1)
        # centre pixel (2, 2): +X (right) is 0, +Y (row 0 side, up) is +pi/2, -X is pi, -Y is -pi/2
        self.assertAlmostEqual(phase[2, 4], 0.0)
        self.assertAlmostEqual(phase[0, 2], math.pi / 2)
        self.assertAlmostEqual(phase[2, 0], math.pi)
        self.assertAlmostEqual(phase[4, 2], -math.pi / 2)
        # signed winding along the border counterclockwise seen from +Z (+Y up = toward row 0) is +l
        n = 21
        middle = n // 2
        path = ([(r, n - 1) for r in range(middle, 0, -1)] + [(0, c) for c in range(n - 1, 0, -1)]
                + [(r, 0) for r in range(0, n - 1)] + [(n - 1, c) for c in range(0, n - 1)]
                + [(r, n - 1) for r in range(n - 1, middle - 1, -1)])
        for charge in (1, 5, -3):
            phase = M.generate("vortex", {**LCOS, "pixel_count": [n, n]}, charge=charge)
            loop = [phase[r, c] for r, c in path]
            winding = sum(M.wrapped_error(np.float64(b), np.float64(a)) for a, b in zip(loop, loop[1:]))
            self.assertAlmostEqual(winding / (2 * math.pi), charge, places=9)

    def test_vortex_centre_offset(self):
        grid = {**LCOS, "pixel_count": [5, 5]}
        phase = M.generate("vortex", grid, charge=1, centre_mm=(0.008, 0.0))
        self.assertAlmostEqual(phase[2, 2], math.pi)  # the array centre lies at -X of the vortex centre

    def test_lens_focuses_for_positive_focal_length(self):
        import numpy as np

        grid = {**LCOS, "pixel_count": [9, 9]}
        phase = M.generate("lens", grid, focal_length_mm=100.0, wavelength_nm=532.0)
        self.assertEqual(phase[4, 4], 0.0)
        self.assertTrue(np.all(np.diff(phase[4, 4:]) < 0))  # phase falls outward: toward the axis on +X
        x = 4 * 0.008
        self.assertAlmostEqual(phase[4, 8], -math.pi * x * x / (532e-6 * 100.0))
        np.testing.assert_allclose(phase, phase[::-1, ::-1])

    def test_vortex_blaze_is_the_sum(self):
        import numpy as np

        total = M.generate("vortex-blaze", LCOS, charge=2, period_px=3)
        np.testing.assert_allclose(total, M.generate("vortex", LCOS, charge=2) + M.generate("blaze", LCOS,
                                                                                              period_px=3))

    def test_binary_patterns(self):
        import numpy as np

        stripes = M.generate("stripes", DMD, period_px=4)
        self.assertEqual(stripes.dtype, np.uint8)
        self.assertEqual(stripes[0].tolist(), [1, 1, 0, 0, 1, 1, 0, 0])
        duty = M.generate("binary-grating", DMD, period_px=4, duty=0.25)
        self.assertEqual(duty[0].tolist(), [1, 0, 0, 0, 1, 0, 0, 0])
        horizontal = M.generate("binary-grating", DMD, period_px=2, angle_deg=90)
        self.assertEqual(horizontal[:, 0].tolist(), [1, 0, 1, 0])
        board = M.generate("checkerboard", DMD)
        self.assertEqual(board[:2, :3].tolist(), [[0, 1, 0], [1, 0, 1]])
        phase = M.generate("binary-grating", LCOS, period_px=2)
        self.assertEqual(sorted(set(phase[0].tolist())), [0.0, math.pi])
        self.assertTrue(np.all(M.generate("uniform", DMD, value=1) == 1))

    def test_stripes_turned_by_quarter_turns_stay_exact(self):
        """cos(180 deg) and sin(180 deg) carry a last-digit residue; times a pixel index it moved exact period
        boundaries across mod 1, so 180 / 270 deg stripes drifted by a column from row to row (on-fraction 0.4999986
        and 0.4997 on a full-size DMD). The reference is integer arithmetic on the lattice index."""
        import numpy as np

        full = {**DMD, "pixel_count": [1920, 1080]}
        column = np.arange(1920)[None, :] + np.zeros((1080, 1), dtype=int)
        row = np.arange(1080)[:, None] + np.zeros((1, 1920), dtype=int)
        lattice = {0: column, 90: -row, 180: -column, 270: row}  # u = c along +X, v = -r along +Y
        for angle in (0, 90, 180, 270, -90, -180, -270, 360, 450, 720):
            with self.subTest(angle=angle):
                states = M.generate("stripes", full, period_px=8, angle_deg=angle)
                expected = (np.mod(lattice[angle % 360], 8) < 4).astype(np.uint8)
                np.testing.assert_array_equal(states, expected)
                self.assertEqual(float(states.mean()), 0.5)
        slm = {**LCOS, "pixel_count": [1920, 1080]}
        np.testing.assert_array_equal(M.generate("blaze", slm, period_px=8, angle_deg=180),
                                      -M.generate("blaze", slm, period_px=8))
        self.assertEqual(M._turn(-90.0), (0.0, -1.0))
        self.assertEqual(M._turn(30.0), (math.cos(math.radians(30.0)), math.sin(math.radians(30.0))))

    def test_unsupported_and_missing(self):
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.generate("vortex", DMD, charge=1)
        self.assertEqual(caught.exception.code, "PATTERN_KIND_UNSUPPORTED")
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.generate("blaze", LCOS)
        self.assertEqual(caught.exception.code, "PARAMETER_MISSING")
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.generate("uniform", DMD, value=0.5)
        self.assertEqual(caught.exception.code, "BAD_ARGUMENT")


@requires_numpy
class QuantizationTests(unittest.TestCase):
    def test_linear_levels_round_trip(self):
        import numpy as np

        response = M.linear_response(256, 532)
        phases = M.level_phases(response)
        levels, shown, error = M.quantize(phases.reshape(16, 16), response)
        self.assertEqual(levels.dtype, np.uint8)
        self.assertEqual(levels.ravel().tolist(), list(range(256)))
        np.testing.assert_array_equal(shown.ravel(), phases)
        self.assertEqual(error["max_abs"], 0.0)
        # a phase and the same phase plus whole turns quantize alike
        again, _shown, _error = M.quantize(phases.reshape(16, 16) + 4 * math.pi, response)
        np.testing.assert_array_equal(again, levels)

    def test_linear_quantization_error_is_half_a_step(self):
        import numpy as np

        response = M.linear_response(8, 532)
        target = np.linspace(0, 2 * math.pi, 4001)[:-1] + 1e-7  # no exact ties (those go to the lowest level)
        levels, shown, error = M.quantize(target, response)
        step = 2 * math.pi / 8
        self.assertLessEqual(error["max_abs"], step / 2 + 1e-12)
        self.assertAlmostEqual(error["rms"], step / math.sqrt(12), delta=step * 1e-3)
        # nearest modulo 2 pi: just below 2 pi rounds up to level 0
        self.assertEqual(M.quantize(np.array([2 * math.pi - 0.01]), response)[0].tolist(), [0])
        np.testing.assert_array_equal(levels, np.mod(np.floor(target / step + 0.5), 8).astype(int))

    def test_stroke_wrap_of_a_linear_response(self):
        import numpy as np

        response = M.linear_response(4, 532, stroke_rad="9.42477796076938")  # 3 pi over 4 levels
        levels, shown, error = M.quantize(np.array([0.0, 3 * math.pi / 4, 2 * math.pi, 3 * math.pi]), response,
                                          wrap="stroke")
        self.assertEqual(levels.tolist(), [0, 1, 3, 0])
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.quantize(np.zeros(2), {"kind": "TABLE", "phase_rad": ["0", "1"]}, wrap="stroke")
        self.assertEqual(caught.exception.code, "WRAP_STROKE_NEEDS_LINEAR")

    def test_table_inversion_monotonic_and_not(self):
        import numpy as np

        rising = {"kind": "TABLE", "phase_rad": [str(v) for v in (0.0, 0.5, 1.5, 3.0, 4.5, 6.0)]}
        levels, shown, _error = M.quantize(np.array([0.1, 1.4, 2.0, 2.6, 6.1, 6.2]), rising)
        self.assertEqual(levels.tolist(), [0, 2, 2, 3, 5, 0])
        # a non-monotonic table: every entry maps back to its own level, ties to the lowest level
        table = [0.0, 2.0, 1.0, 4.0, 3.0, 5.5, 2.0]
        wiggly = {"kind": "TABLE", "phase_rad": [str(v) for v in table]}
        levels, shown, error = M.quantize(np.array(table), wiggly)
        self.assertEqual(levels.tolist(), [0, 1, 2, 3, 4, 5, 1])
        self.assertEqual(error["max_abs"], 0.0)
        # a table spanning less than 2 pi: a phase in the gap goes to the nearer end, modulo 2 pi
        short = {"kind": "TABLE", "phase_rad": ["0", "1", "2", "3"]}
        self.assertEqual(M.quantize(np.array([3.4, 5.9]), short)[0].tolist(), [3, 0])

    def test_table_quantization_uses_only_phase_even_at_low_amplitude(self):
        import numpy as np

        table = {"kind": "TABLE", "phase_rad": ["0", "1", "1.0001", "3"]}
        target = np.array([0.99, 1.0001, 0.5])
        expected = M.quantize(target, table)
        levels, shown, error = M.quantize(target, {**table, "amplitude": ["1", "0.05", "1", "1"]})
        self.assertEqual(levels.tolist(), [1, 2, 0])
        np.testing.assert_array_equal(levels, expected[0])
        np.testing.assert_array_equal(shown, expected[1])
        self.assertEqual(error, expected[2])

    def test_table_equals_linear_when_it_lists_the_same_phases(self):
        import numpy as np

        linear = M.linear_response(16, 633)
        table = {"kind": "TABLE", "phase_rad": [repr(float(v)) for v in M.level_phases(linear)]}
        target = M.generate("vortex-blaze", {**LCOS, "pixel_count": [32, 24]}, charge=3, period_px=5)
        np.testing.assert_array_equal(M.quantize(target, linear)[0], M.quantize(target, table)[0])


@requires_numpy
class EncodingTests(unittest.TestCase):
    def test_npy_is_canonical_and_pickle_free(self):
        import numpy as np

        levels, _shown, _error = M.quantize(M.generate("blaze", LCOS, period_px=4), M.linear_response(4, 532))
        self.assertEqual(levels[0].tolist(), [0, 1, 2, 3, 0, 1, 2, 3])
        data = M.npy_bytes(levels, "LEVELS")
        self.assertEqual(hashlib.sha256(data).hexdigest(), BLAZE_4_LEVELS_SHA256)
        board = M.npy_bytes(M.generate("checkerboard", DMD, cell_px=2), "BINARY")
        self.assertEqual(hashlib.sha256(board).hexdigest(), CHECKERBOARD_2_SHA256)
        loaded = np.load(io.BytesIO(data), allow_pickle=False)
        self.assertEqual((loaded.dtype.str, loaded.shape), ("|u1", (4, 8)))
        phase = M.wrap_phase(M.generate("vortex", LCOS, charge=5))
        first, second = M.npy_bytes(phase), M.npy_bytes(phase.copy(order="F"))
        self.assertEqual(first, second)
        self.assertEqual(np.load(io.BytesIO(first), allow_pickle=False).dtype.str, "<f8")
        wide = M.npy_bytes(np.array([[0, 1023]], dtype=np.uint16), "LEVELS")
        self.assertEqual(np.load(io.BytesIO(wide), allow_pickle=False).dtype.str, "<u2")

    def test_wrap_is_half_open(self):
        import numpy as np

        wrapped = M.wrap_phase(np.array([-1e-18, 0.0, 2 * math.pi, -math.pi, 7.0]))
        self.assertTrue(np.all((wrapped >= 0) & (wrapped < 2 * math.pi)))

    def test_png_values_and_bytes(self):
        import numpy as np

        phase = np.array([[0.0, math.pi / 2], [math.pi, 2 * math.pi - 1e-9]])
        self.assertEqual(M.png_values(phase, "PHASE_RAD", 8).tolist(), [[0, 64], [128, 0]])
        self.assertEqual(M.png_values(np.array([[0, 1]]), "BINARY", 16).tolist(), [[0, 65535]])
        width, height, bits, rows = read_png(M.png_bytes(np.array([[0, 300], [1023, 7]]), "LEVELS", 16))
        self.assertEqual((width, height, bits, rows), (2, 2, 16, [[0, 300], [1023, 7]]))
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.png_values(np.array([[0, 300]]), "LEVELS", 8)
        self.assertEqual(caught.exception.code, "PNG_BITS_TOO_FEW")
        width, height, bits, rows = read_png(M.png_bytes(M.generate("checkerboard", DMD), "BINARY"))
        self.assertEqual((width, height, bits, rows[0][:3], rows[1][:3]), (8, 4, 8, [0, 255, 0], [255, 0, 255]))


@requires_engine
class ProfileValidationTests(unittest.TestCase):
    def test_every_profile_validates_with_the_engine_contract(self):
        from os_optics._vendor.shared_contracts.design_catalog.modulator import ModulatorModelV1

        for name in M.PROFILES:
            document = M.profile(name, wavelength_nm=532)
            self.assertEqual((document["schema"], document["status"], document["name"]),
                             ("os-optics-kit.modulator-profile", "COMPLETED", name))
            model = ModulatorModelV1.model_validate(document["model"])
            self.assertEqual(model.status.value, "DECLARED")
            self.assertEqual(document["model"]["mechanism"], M.PROFILES[name]["model"]["mechanism"])

    def test_profile_command_writes_the_model(self):
        with TempDir() as tmp:
            code, out, err = invoke(M.main, ["profile", "dmd-1920x1080-7.56um", "--out", str(tmp / "dmd.json")])
            self.assertEqual(code, 0, err)
            written = json.loads((tmp / "dmd.json").read_text(encoding="utf-8"))
            self.assertEqual(written, out["model"])
            self.assertEqual(written["tilt_axis_angle_deg"], "45")
            code, _out, err = invoke(M.main, ["profile", "dmd-1920x1080-7.56um", "--out", str(tmp / "dmd.json")])
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "OUTPUT_EXISTS"))

    def test_invalid_model_is_refused(self):
        with self.assertRaises(M.wc.WorkflowError) as caught:
            M.validate_model({**SMALL_DMD_MODEL, "off_tilt_deg": "12"})
        self.assertEqual(caught.exception.code, "MODEL_INVALID")


@requires_engine
class PatternCommandTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        (self.tmp / "lcos.json").write_text(json.dumps(SMALL_LCOS_MODEL), encoding="utf-8")
        (self.tmp / "dmd.json").write_text(json.dumps(SMALL_DMD_MODEL), encoding="utf-8")

    def tearDown(self):
        self._tmp.__exit__(None, None, None)

    def run_pattern(self, *argv, expect=0):
        code, out, err = invoke(M.main, ["pattern", *argv])
        self.assertEqual(code, expect, err)
        return out if expect == 0 else json.loads(err)["error"]

    def test_levels_file_binds_by_sha256(self):
        import numpy as np
        from os_optics._vendor.shared_contracts.design_catalog.modulator import FilePatternV1

        out = self.run_pattern("blaze", "--model", str(self.tmp / "lcos.json"), "--period-px", "8", "--response",
                               "model", "--wavelength-nm", "532", "--out", str(self.tmp / "blaze.npy"),
                               "--png", str(self.tmp / "blaze.png"))
        path = self.tmp / "blaze.npy"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(out["file"]["sha256"], digest)
        self.assertEqual(out["modulator_pattern"], {"kind": "FILE", "content": "LEVELS", "file_name": "blaze.npy",
                                                    "sha256": digest})
        FilePatternV1.model_validate(out["modulator_pattern"])
        levels = np.load(path, allow_pickle=False)
        self.assertEqual((levels.shape, levels.dtype.str), ((8, 16), "|u1"))
        self.assertEqual(levels[0, :8].tolist(), list(range(8)))
        quantization = out["quantization"]
        self.assertEqual((quantization["levels"], quantization["wrap"], quantization["response_in_model"]),
                         (8, "2pi", True))
        self.assertLess(quantization["error_rad"]["max_abs"], 1e-12)
        _w, _h, bits, rows = read_png((self.tmp / "blaze.png").read_bytes())
        self.assertEqual(rows, levels.tolist())
        self.assertEqual(out["png"]["sha256"], hashlib.sha256((self.tmp / "blaze.png").read_bytes()).hexdigest())
        # the same request again gives the same bytes
        again = self.run_pattern("blaze", "--model", str(self.tmp / "lcos.json"), "--period-px", "8", "--response",
                                 "model", "--wavelength-nm", "532", "--out", str(self.tmp / "blaze.npy"),
                                 "--overwrite")
        self.assertEqual(again["file"]["sha256"], digest)

    def test_phase_file_and_quantized_phases(self):
        import numpy as np

        out = self.run_pattern("vortex", "--model", str(self.tmp / "lcos.json"), "--charge", "5", "--out",
                               str(self.tmp / "vortex.npy"))
        self.assertEqual((out["content"], out["quantization"], out["file"]["dtype"]), ("PHASE_RAD", None, "<f8"))
        phase = np.load(self.tmp / "vortex.npy", allow_pickle=False)
        self.assertTrue(np.all((phase >= 0) & (phase < 2 * math.pi)))
        table = {"kind": "TABLE", "wavelength_nm": "633", "data_kind": "MEASURED",
                 "phase_rad": ["0", "0.9", "1.7", "2.6", "3.3", "4.4", "5.0", "5.9", "5.5"]}
        (self.tmp / "table.json").write_text(json.dumps(table), encoding="utf-8")
        levels = self.run_pattern("vortex", "--model", str(self.tmp / "lcos.json"), "--charge", "5", "--response",
                                  str(self.tmp / "table.json"), "--out", str(self.tmp / "v-levels.npy"))
        phases = self.run_pattern("vortex", "--model", str(self.tmp / "lcos.json"), "--charge", "5", "--response",
                                  str(self.tmp / "table.json"), "--content", "PHASE_RAD", "--out",
                                  str(self.tmp / "v-phases.npy"))
        self.assertFalse(levels["quantization"]["response_in_model"])
        indices = np.load(self.tmp / "v-levels.npy", allow_pickle=False)
        shown = np.load(self.tmp / "v-phases.npy", allow_pickle=False)
        np.testing.assert_array_equal(shown, np.array([float(v) for v in table["phase_rad"]])[indices])
        self.assertEqual(phases["quantization"]["error_rad"], levels["quantization"]["error_rad"])

    def test_dmd_binary_file(self):
        import numpy as np

        out = self.run_pattern("checkerboard", "--model", str(self.tmp / "dmd.json"), "--cell-px", "2", "--out",
                               str(self.tmp / "board.npy"))
        self.assertEqual((out["content"], out["modulator_pattern"]["content"], out["statistics"]["on_fraction"]),
                         ("BINARY", "BINARY", 0.5))
        self.assertEqual(set(np.load(self.tmp / "board.npy", allow_pickle=False).ravel().tolist()), {0, 1})

    def test_profile_device(self):
        out = self.run_pattern("uniform", "--profile", "dmd-1920x1080-10.8um", "--value", "1", "--out",
                               str(self.tmp / "on.npy"))
        self.assertEqual((out["device"]["profile"], out["file"]["shape"], out["statistics"]["on_fraction"]),
                         ("dmd-1920x1080-10.8um", [1080, 1920], 1.0))

    def test_refusals(self):
        lcos, dmd = str(self.tmp / "lcos.json"), str(self.tmp / "dmd.json")
        cases = [
            (("blaze", "--model", dmd, "--period-px", "4"), "PATTERN_KIND_UNSUPPORTED"),
            (("stripes", "--model", dmd, "--period-px", "4", "--levels", "4"), "BAD_ARGUMENT"),
            (("blaze", "--model", lcos), "PARAMETER_MISSING"),
            (("blaze", "--model", lcos, "--period-px", "4", "--response", "model", "--wavelength-nm", "633"),
             "RESPONSE_NOT_AT_WAVELENGTH"),
            (("blaze", "--model", lcos, "--period-px", "4", "--levels", "16", "--response", "model",
              "--wavelength-nm", "532"), "LEVELS_MISMATCH"),
            (("blaze", "--model", lcos, "--period-px", "4", "--levels", "16"), "PARAMETER_MISSING"),
            (("blaze", "--model", lcos, "--period-px", "4", "--content", "LEVELS"), "BAD_ARGUMENT"),
        ]
        for argv, code in cases:
            with self.subTest(argv=argv):
                error = self.run_pattern(*argv, "--out", str(self.tmp / "x.npy"), expect=4)
                self.assertEqual(error["code"], code)
        error = self.run_pattern("uniform", "--model", lcos, "--out", str(self.tmp / "bad name.npy"), expect=4)
        self.assertEqual(error["code"], "PATTERN_INVALID")
        (self.tmp / "taken.npy").write_bytes(b"keep")
        error = self.run_pattern("uniform", "--model", lcos, "--out", str(self.tmp / "taken.npy"), expect=4)
        self.assertEqual(error["code"], "OUTPUT_EXISTS")
        self.assertEqual((self.tmp / "taken.npy").read_bytes(), b"keep")
        self.assertFalse(Path(self.tmp / "x.npy").exists())


class HelpTests(unittest.TestCase):
    def test_help_without_engine(self):
        from tests.test_cli import run_blocked

        for argv in (("modulator", "--help"), ("modulator", "pattern", "--help")):
            done = run_blocked(["os_optics", "numpy"], *argv)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(done.stdout.startswith("usage: os-optics-kit modulator"))

    @unittest.skipIf(HAS_ENGINE, "the engine is installed")
    def test_profile_needs_the_engine(self):
        code, _out, err = invoke(M.main, ["profile", "lcos-phase-1920x1200-8um"])
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "ENGINE_NOT_INSTALLED"))


if __name__ == "__main__":
    unittest.main()
