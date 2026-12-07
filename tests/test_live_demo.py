"""``os-optics-kit live demo``: the ensemble plan (seats, workstreams, edits, pacing) and its input checks without the
Engine; one short real ensemble of the two quick lens cases with the Engine."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from os_optics_kit.live import demo
from os_optics_kit.live.channel import valid_stream_id
from tests.workflow_fixtures import KIT, ROOT, TempDir, quiet_environment, requires_engine

CASES = ROOT / "cases"


def _document(case: str) -> dict:
    return json.loads((CASES / case / "project.json").read_text(encoding="utf-8"))


def _lenses(cases=demo.DEFAULT_CASES) -> list:
    return [(case, demo.LENSES[case]["name"], _document(case)) for case in cases]


def _main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = demo.main(argv)
    return code, out.getvalue(), err.getvalue()


class EnsemblePlanTests(unittest.TestCase):
    def test_default_ensemble_seats_and_workstreams(self):
        plan = demo.plan_show(_lenses())
        self.assertEqual(demo.seat_table(plan), {"A1": ["sonnar-d", "sonnar-f", "sonnar-c"],
                                                 "A2": ["mwir", "achromat"], "A3": ["aspheric", "zoom"]})
        ids = [w["id"] for w in plan]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(valid_stream_id(i) for i in ids))
        self.assertEqual({w["project_name"] for w in plan},
                         {"Sonnar telephoto", "MWIR imager", "Aspheric f/3.5", "Achromatic objective",
                          "Three-group zoom"})
        for ws in plan:  # names and labels are what `live run --agent/--project-name/--label` accepts
            for text in (ws["seat"], ws["project_name"], ws["label"]):
                self.assertTrue(1 <= len(text) <= 48 and text.isprintable(), text)
        heavy = [w for w in plan if w["heavy"]]
        self.assertEqual(sorted(w["id"] for w in heavy), ["aspheric", "mwir", "sonnar-c", "sonnar-d", "sonnar-f"])
        # A1 dispatches several long runs that overlap: its three lines start within the first minute.
        self.assertTrue(all(w["delay_s"] <= 60 for w in plan if w["seat"] == "A1"))

    def test_start_order_and_gaps(self):
        plan = {w["id"]: w for w in demo.plan_show(_lenses(), stagger_s=10.0, gap_s=25.0)}
        heavy_starts = sorted((w["delay_s"], w["id"]) for w in plan.values() if w["heavy"])
        # two of the lead's lines (A1 runs them at once), then the longest other runs, then the lead's other line
        self.assertEqual([i for _s, i in heavy_starts], ["sonnar-d", "sonnar-f", "aspheric", "mwir", "sonnar-c"])
        self.assertEqual([s for s, _i in heavy_starts], [0.0, 10.0, 20.0, 30.0, 40.0])
        self.assertEqual((plan["achromat"]["delay_s"], plan["zoom"]["delay_s"]), (5.0, 25.0))
        self.assertEqual((plan["achromat"]["gap_s"], plan["sonnar-d"]["gap_s"]), (50.0, 25.0))
        # 9 long runs in all: a quick series is spread over them, whatever the host's speed
        self.assertEqual(plan["zoom"]["after_heavy"], [0, 0, 1, 3, 5, 7])
        self.assertEqual(plan["sonnar-f"]["after_heavy"], [0, 0])
        quick_only = demo.plan_show(_lenses(("achromatic-imaging", "three-group-zoom")), rounds=1)
        self.assertEqual([w["after_heavy"] for w in quick_only], [[0, 0, 0, 0]] * 2)

    def test_attempts_per_lens(self):
        plan = {w["id"]: w for w in demo.plan_show(_lenses(), rounds=2)}
        self.assertEqual({i: len(w["attempts"]) for i, w in plan.items()},
                         {"sonnar-d": 2, "sonnar-f": 2, "sonnar-c": 2, "mwir": 2, "aspheric": 1, "achromat": 6,
                          "zoom": 6})
        self.assertIsNone(plan["sonnar-d"]["attempts"][0])
        self.assertEqual({op["changes"]["wavelength_nm"] for op in plan["sonnar-f"]["attempts"][0]}, {486.1327})
        self.assertEqual(plan["mwir"]["attempts"][1][0]["op"], "set_observation_pose")
        short = {w["id"]: len(w["attempts"]) for w in demo.plan_show(_lenses(), rounds=1)}
        self.assertEqual((short["sonnar-d"], short["achromat"], short["zoom"]), (1, 4, 4))

    def test_focus_sweep_closes_in_on_the_design_focus(self):
        document = _document("achromatic-imaging")
        design = document["observations"][0]["pose"]["position_mm"][0]
        sweep = demo._focus_sweep(document, 6)
        shifts = [round(a[0]["position_mm"][0] - design, 3) for a in sweep]
        self.assertEqual(shifts, [1.2, -0.96, 0.72, -0.48, 0.24, 0.0])

    def test_zoom_positions_are_the_case_study_solution(self):
        study = json.loads((CASES / "three-group-zoom" / "studies" / "zoom.json").read_text(encoding="utf-8"))
        table = {efl: (v, c) for efl, v, c in demo.ZOOM_MM}
        for anchor in study["anchors"]:
            v, c = table[anchor["efl_mm"]]
            self.assertAlmostEqual(v, anchor["positions_mm"]["variator"], places=3)
            self.assertAlmostEqual(c, anchor["positions_mm"]["compensator"], places=3)
        series = demo._zoom_series(_document("three-group-zoom"), 6)
        variator = [ops[0]["position_mm"][0] for ops in series]
        self.assertEqual((variator[0], variator[-1]), (table[35.0][0], table[105.0][0]))
        self.assertEqual(variator, sorted(variator))  # wide to tele
        self.assertTrue(all([op["instance_id"] for op in ops] == ["G2", "G3"] for ops in series))

    def test_one_lens_is_one_seat_and_seats_deal_in_turn(self):
        sonnar = demo.plan_show(_lenses(("sonnar-telephoto-lens",)), seats=3)
        self.assertEqual(demo.seat_table(sonnar), {"A1": ["sonnar-d", "sonnar-f", "sonnar-c"]})
        alone = demo.plan_show(_lenses(), seats=1)
        self.assertEqual(set(demo.seat_table(alone)), {"A1"})
        two = demo.plan_show(_lenses(), seats=2)
        self.assertEqual(demo.seat_table(two)["A2"], ["mwir", "aspheric", "achromat", "zoom"])
        five = demo.plan_show(_lenses(), seats=5)
        self.assertEqual(demo.seat_table(five), {"A1": ["sonnar-d", "sonnar-f", "sonnar-c"], "A2": ["mwir"],
                                                 "A3": ["aspheric"], "A4": ["achromat"], "A5": ["zoom"]})
        # the first lens is A1's, whichever it is
        quick = demo.plan_show(_lenses(("three-group-zoom", "achromatic-imaging")), seats=2)
        self.assertEqual(demo.seat_table(quick), {"A1": ["zoom"], "A2": ["achromat"]})

    def test_own_project_is_the_wavelength_variants(self):
        plan = demo.plan_show([(None, "my lens", _document("sonnar-telephoto-lens"))], streams=2, rounds=3)
        self.assertEqual([(w["id"], w["seat"], len(w["attempts"])) for w in plan],
                         [("d-line", "A1", 3), ("f-line", "A1", 3)])
        self.assertTrue(all(w["heavy"] and w["project_name"] == "my lens" for w in plan))


class ChoiceAndInputTests(unittest.TestCase):
    def test_choose_lenses(self):
        self.assertEqual(demo.choose_lenses(None, None, None), list(demo.DEFAULT_CASES))
        self.assertEqual(demo.choose_lenses(None, 1, None), ["sonnar-telephoto-lens"])
        self.assertEqual(demo.choose_lenses(["aspheric-lens", "three-group-zoom"], None, None),
                         ["aspheric-lens", "three-group-zoom"])
        self.assertEqual(demo.choose_lenses(None, None, Path("p.json")), [None])
        for cases, lenses, project in ((["nope"], None, None), (["aspheric-lens", "aspheric-lens"], None, None),
                                       (["aspheric-lens"], 2, None), (None, 0, None), (None, 6, None),
                                       (["aspheric-lens"], None, Path("p.json")), (None, 2, Path("p.json"))):
            with self.assertRaises(demo.DemoError, msg=(cases, lenses, project)):
                demo.choose_lenses(cases, lenses, project)

    def test_refused_input_is_a_json_error_with_exit_4_and_no_files(self):
        with TempDir() as tmp:
            dest = tmp / "show"
            for argv, code in ((["--case", "nope"], "UNKNOWN_CASE"), (["--seats", "0"], "USAGE"),
                               (["--seats", "9"], "USAGE"), (["--lenses", "6"], "USAGE"),
                               (["--streams", "5"], "USAGE"), (["--rounds", "0"], "USAGE"),
                               (["--max-heavy", "0"], "USAGE"), (["--gap-s", "-1"], "USAGE"),
                               (["--stagger-s", "nan"], "USAGE"), (["--port", "70000"], "USAGE"),
                               (["--case", "aspheric-lens", "--lenses", "2"], "USAGE"),
                               (["--project", "p.json", "--case", "aspheric-lens"], "USAGE")):
                status, out, err = _main(["--dest", str(dest), "--no-open", *argv])
                self.assertEqual((status, out), (4, ""), argv)
                self.assertEqual(json.loads(err)["error"]["code"], code, argv)
            self.assertFalse(dest.exists())
            status, _out, err = _main(["--bogus"])
            self.assertEqual((status, json.loads(err)["error"]["code"]), (4, "USAGE"))

    def test_signal_handlers_are_restored(self):
        before = signal.getsignal(signal.SIGTERM)
        self.assertEqual(_main(["--seats", "0"])[0], 4)
        self.assertIs(signal.getsignal(signal.SIGTERM), before)


class PacingTests(unittest.TestCase):
    def test_long_run_slots_are_first_come_first_served(self):
        show = demo._Show(max_heavy=2, reveal_s=0.0, stop=threading.Event())
        self.assertTrue(show.acquire(True) and show.acquire(True))
        got: list[int] = []

        def wait(n: int) -> None:
            if show.acquire(True):
                got.append(n)

        threads = []
        for n in range(3):
            threads.append(threading.Thread(target=wait, args=(n,)))
            threads[-1].start()
            time.sleep(0.1)  # queue them in order
        self.assertEqual(got, [])
        show.release(True)
        threads[0].join(timeout=5)
        self.assertEqual(got, [0])
        show.release(True)
        show.release(True)
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(got, [0, 1, 2])

    def test_the_longest_waiting_run_goes_first(self):
        show = demo._Show(max_heavy=1, reveal_s=0.0, stop=threading.Event())
        self.assertTrue(show.acquire(True, est_s=85))
        got: list[float] = []
        threads = [threading.Thread(target=lambda e=e: show.acquire(True, est_s=e) and got.append(e))
                   for e in (85, 160)]
        for thread in threads:
            thread.start()
            time.sleep(0.1)
        show.release(True)
        time.sleep(0.6)
        self.assertEqual(got, [160])  # it asked later but runs longer
        show.release(True)
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(got, [160, 85])

    def test_quick_runs_keep_their_results_apart(self):
        stop = threading.Event()
        show = demo._Show(max_heavy=1, reveal_s=0.4, stop=stop)
        t0 = time.monotonic()
        self.assertTrue(show.acquire(False))
        show.release(False)  # a result now: the next quick run waits the reveal time
        self.assertTrue(show.acquire(False))
        self.assertGreaterEqual(time.monotonic() - t0, 0.38)
        got: list[bool] = []
        waiting = threading.Thread(target=lambda: got.append(show.acquire(False, after_heavy=2)))
        waiting.start()
        self.assertTrue(show.acquire(True))
        show.release(True)  # one long run ended: the quick run still waits for the second
        time.sleep(0.6)
        self.assertEqual(got, [])
        show.forfeit(1)  # a long run that will never run counts as ended
        waiting.join(timeout=5)
        self.assertEqual(got, [True])
        idle = demo._Show(max_heavy=1, reveal_s=0.0, stop=stop, idle_s=0.3)
        t1 = time.monotonic()
        self.assertTrue(idle.acquire(False, after_heavy=5))  # no result for idle_s: it may run ahead
        self.assertGreaterEqual(time.monotonic() - t1, 0.28)
        stop.set()
        self.assertFalse(show.acquire(False))
        self.assertFalse(show.acquire(True))


@requires_engine
class EnsembleRunTests(unittest.TestCase):
    """A real ensemble of the two quick lenses (about 2 s per run)."""

    @classmethod
    def setUpClass(cls):
        quiet_environment()

    def _demo(self, dest: Path, *extra: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, *KIT, "live", "demo", "--dest", str(dest), "--case",
                                 "achromatic-imaging", "--case", "three-group-zoom", "--seats", "2", "--rounds", "1",
                                 "--stagger-s", "0", "--gap-s", "0", "--no-open", *extra],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def test_quick_ensemble_streams_carry_seats_projects_and_runs(self):
        with TempDir() as tmp:
            dest = tmp / "show"
            proc = self._demo(dest, "--exit-when-done")
            out, err = proc.communicate(timeout=240)
            self.assertEqual(proc.returncode, 0, err)
            ready, ended = [json.loads(line) for line in out.splitlines()]
            self.assertEqual((ready["status"], ended["status"]), ("READY", "RUNS_ENDED"))
            self.assertEqual(ready["seats"], {"A1": ["achromat"], "A2": ["zoom"]})
            expected = {"achromat": ("A1", "Achromatic objective"), "zoom": ("A2", "Three-group zoom")}
            for sid, (seat, name) in expected.items():
                doc = json.loads((dest / "channel" / "streams" / sid / "stream.json").read_text(encoding="utf-8"))
                self.assertEqual((doc["agent"], doc["project_name"], doc["attempt"]), (seat, name, 4))
                self.assertIsNotNone(doc["changes"])  # every quick attempt is an edit with its change record
                for attempt in range(1, 5):
                    self.assertTrue((dest / "runs" / sid / f"a{attempt}" / "manifest.json").is_file())
                    self.assertTrue((dest / "channel" / "streams" / sid / f"end-{attempt}.json").is_file())
            runs = {s["id"]: s["runs"] for s in ended["streams"]}
            self.assertEqual({sid: [r["attempt"] for r in r_] for sid, r_ in runs.items()},
                             {"achromat": [1, 2, 3, 4], "zoom": [1, 2, 3, 4]})
            self.assertTrue(all(r["exit_code"] in (0, 1) for r_ in runs.values() for r in r_))
            # the focus sweep ends on the design focus: its last attempt meets every target
            self.assertEqual(runs["achromat"][-1]["met"], "5/5")
            self.assertEqual(ready["streams"][0]["project_name"], "Achromatic objective")

            # A second start reuses its own folder, and a foreign non-empty one is refused.
            (dest / "runs" / "stale").mkdir()
            proc = self._demo(dest, "--exit-when-done", "--rounds", "1")
            proc.communicate(timeout=240)
            self.assertEqual(proc.returncode, 0)
            self.assertFalse((dest / "runs" / "stale").exists())
            foreign = tmp / "foreign"
            foreign.mkdir()
            (foreign / "keep.txt").write_text("keep", encoding="utf-8")
            proc = self._demo(foreign)
            _out, err = proc.communicate(timeout=60)
            self.assertEqual((proc.returncode, json.loads(err)["error"]["code"]), (4, "OUTPUT_EXISTS"))

    @unittest.skipIf(os.name == "nt", "POSIX signal")
    def test_sigterm_stops_runs_and_viewer(self):
        with TempDir() as tmp:
            proc = self._demo(tmp / "show")
            assert proc.stdout is not None
            ready = json.loads(proc.stdout.readline())
            self.assertEqual(ready["status"], "READY")
            time.sleep(1.0)
            proc.send_signal(signal.SIGTERM)
            out, _err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 130)
            self.assertNotIn("RUNS_ENDED", out)
            import urllib.request

            with self.assertRaises(OSError):
                urllib.request.urlopen(ready["url"], timeout=2)

    @unittest.skipIf(os.name == "nt", "POSIX signal")
    def test_a_repeated_sigterm_does_not_cut_the_stop_short(self):
        with TempDir() as tmp:
            proc = self._demo(tmp / "show")
            assert proc.stdout is not None
            ready = json.loads(proc.stdout.readline())
            self.assertEqual(ready["status"], "READY")
            time.sleep(1.0)
            proc.send_signal(signal.SIGTERM)
            time.sleep(0.3)  # the demo is stopping its runs: a second signal must not leave the viewer behind
            proc.send_signal(signal.SIGTERM)
            _out, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 130)
            self.assertNotIn("Traceback", err)
            import urllib.request

            with self.assertRaises(OSError):
                urllib.request.urlopen(ready["url"], timeout=2)


if __name__ == "__main__":
    unittest.main()
