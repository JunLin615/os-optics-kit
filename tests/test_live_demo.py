"""``os-optics-kit live demo``: the ensemble plan (design cases, seats, workstreams, edits, parents, pacing) and its
input checks without the Engine; one short real ensemble of the two quick lens cases with the Engine (their versions,
the achromat's branch and the zoom's retry in the channel)."""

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
from os_optics_kit.workflow_common import canonical_digest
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
    def test_default_ensemble_cases_seats_and_workstreams(self):
        plan = demo.plan_show(_lenses())
        self.assertEqual(demo.seat_table(plan), {"A1": ["sonnar"], "A2": ["mwir", "achromat"],
                                                 "A3": ["aspheric", "zoom"]})
        self.assertEqual([(c["case"], c["title"], c["agent"], c["runs"]) for c in demo.case_table(plan)],
                         [("sonnar", "Sonnar telephoto", "A1", 6), ("mwir", "MWIR imager", "A2", 2),
                          ("aspheric", "Aspheric f/3.5", "A3", 1), ("achromat", "Achromatic objective", "A2", 6),
                          ("zoom", "Three-group zoom", "A3", 6)])
        ids = [w["id"] for w in plan]
        self.assertEqual(ids, ["sonnar-d", "sonnar-f", "sonnar-c", "mwir", "aspheric", "achromat", "zoom"])
        self.assertTrue(all(valid_stream_id(w["id"]) and valid_stream_id(w["case_id"]) for w in plan))
        for ws in plan:  # what `live run --agent/--case-title/--label` accepts
            for text in (ws["seat"], ws["title"], *(step["label"] for step in ws["attempts"])):
                self.assertTrue(1 <= len(text) <= 48 and text.isprintable(), text)
        heavy = [w for w in plan if w["heavy"]]
        self.assertEqual(sorted(w["id"] for w in heavy), ["aspheric", "mwir", "sonnar-c", "sonnar-d", "sonnar-f"])
        # A1 dispatches several long runs that overlap: its three lines start within the first minute.
        self.assertTrue(all(w["delay_s"] <= 60 for w in plan if w["seat"] == "A1"))

    def test_sonnar_lines_are_branches_of_one_case(self):
        plan = {w["id"]: w for w in demo.plan_show(_lenses(), rounds=3)}
        self.assertEqual({plan[i]["case_id"] for i in ("sonnar-d", "sonnar-f", "sonnar-c")}, {"sonnar"})
        d, f = plan["sonnar-d"]["attempts"], plan["sonnar-f"]["attempts"]
        self.assertEqual([(s["parent"], s["base"]) for s in d], [("root", -1), (["sonnar-d", 0], 0),
                                                                 (["sonnar-d", 1], 1)])
        # F and C start from the root version (the shipped design), then continue their own line explicitly
        self.assertEqual([(s["parent"], s["base"]) for s in f], [(["sonnar-d", 0], -1), (["sonnar-f", 0], 0),
                                                                 (["sonnar-f", 1], 1)])
        self.assertEqual(plan["sonnar-c"]["attempts"][0]["parent"], ["sonnar-d", 0])
        self.assertIsNone(d[0]["ops"])  # the root is the design as shipped

    def test_serial_lenses_declare_a_root_then_nothing_but_the_achromat_branch_and_zoom_retry(self):
        # The first run starts the design case (--root): the edit it is would otherwise register the lens's shipped
        # file, its base, as a version of the case first.
        plan = {w["id"]: w for w in demo.plan_show(_lenses(), rounds=1)}
        for lens in ("mwir", "aspheric"):
            self.assertEqual([s["parent"] for s in plan[lens]["attempts"]][:1], ["root"])
            self.assertTrue(all(s["parent"] is None and not s["retry"] for s in plan[lens]["attempts"][1:]))
        achromat = plan["achromat"]["attempts"]
        self.assertEqual([(s["parent"], s["base"]) for s in achromat],
                         [("root", -1), (None, 0), (None, 1), (["achromat", 1], 1)])  # v1 -> v2 -> {v3, v4}
        zoom = plan["zoom"]["attempts"]
        self.assertEqual([(s["label"], s["base"], s["retry"]) for s in zoom],
                         [("35 mm", -1, False), ("70 mm", 0, False), ("70 mm, retry", 1, True),
                          ("105 mm", 1, False)])
        self.assertEqual([s["parent"] for s in zoom], ["root", None, None, None])

    def test_workstream_files_are_new_names_and_a_retry_writes_none(self):
        with TempDir() as tmp:
            base = tmp / "three-group-zoom" / "project.json"
            plan = {w["id"]: w for w in demo.plan_show(_lenses(), rounds=1)}
            stream = demo._Workstream({**plan["zoom"]}, base, tmp, demo._Show(1, 0.0, threading.Event()))
            self.assertEqual([stream.file_of(i).name for i in range(-1, 4)],
                             ["project.json", "zoom-1.json", "zoom-2.json", "zoom-2.json", "zoom-3.json"])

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
        self.assertEqual({op["changes"]["wavelength_nm"] for op in plan["sonnar-f"]["attempts"][0]["ops"]},
                         {486.1327})
        self.assertEqual(plan["mwir"]["attempts"][1]["ops"][0]["op"], "set_observation_pose")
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
        self.assertEqual(demo.seat_table(sonnar), {"A1": ["sonnar"]})
        self.assertEqual([w["seat"] for w in sonnar], ["A1"] * 3)
        alone = demo.plan_show(_lenses(), seats=1)
        self.assertEqual(set(demo.seat_table(alone)), {"A1"})
        two = demo.plan_show(_lenses(), seats=2)
        self.assertEqual(demo.seat_table(two)["A2"], ["mwir", "aspheric", "achromat", "zoom"])
        five = demo.plan_show(_lenses(), seats=5)
        self.assertEqual(demo.seat_table(five), {"A1": ["sonnar"], "A2": ["mwir"], "A3": ["aspheric"],
                                                 "A4": ["achromat"], "A5": ["zoom"]})
        # the first lens is A1's, whichever it is
        quick = demo.plan_show(_lenses(("three-group-zoom", "achromatic-imaging")), seats=2)
        self.assertEqual(demo.seat_table(quick), {"A1": ["zoom"], "A2": ["achromat"]})

    def test_own_project_is_one_case_of_wavelength_branches(self):
        plan = demo.plan_show([(None, "my lens", _document("sonnar-telephoto-lens"))], streams=2, rounds=3)
        self.assertEqual([(w["id"], w["case_id"], w["seat"], len(w["attempts"])) for w in plan],
                         [("d-line", "project", "A1", 3), ("f-line", "project", "A1", 3)])
        self.assertTrue(all(w["heavy"] and w["title"] == "my lens" for w in plan))
        self.assertEqual(plan[1]["attempts"][0]["parent"], ["d-line", 0])

    def test_identity_line_and_registered_version_are_total(self):
        with TempDir() as tmp:
            log = tmp / "run.log"
            log.write_text('{"warning":{"code":"X"}}\n{"live":{"case":"zoom","version":"v2","attempt":3}}\n'
                           "not json\n", encoding="utf-8")
            self.assertEqual(demo._identity(log), {"case": "zoom", "version": "v2", "attempt": 3})
            self.assertEqual(demo._identity(tmp / "missing.log"), {})
            (tmp / "half.log").write_text('{"live":{"case"', encoding="utf-8")
            self.assertEqual(demo._identity(tmp / "half.log"), {})
            project = tmp / "p.json"
            project.write_text('{"b": 1, "a": 2}', encoding="utf-8")
            self.assertEqual(demo._document_digest(project), canonical_digest({"a": 2, "b": 1}))
            self.assertIsNone(demo._registered_version(tmp / "no-channel", "zoom", project))
            self.assertIsNone(demo._registered_version(tmp / "no-channel", "zoom", tmp / "missing.json"))

    def test_a_branch_refocus_moves_on_from_its_own_earlier_shift(self):
        # no wavelength sources: the root ("design") and two focus branches; at rounds=3 an absolute refocus made
        # focus-2's third file equal to the root line's (one version, PARENT_MISMATCH)
        document = _document("achromatic-imaging")
        design = document["observations"][0]["pose"]["position_mm"][0]

        def shifts(variant):
            return [round(op["position_mm"][0] - design, 6) for ops in variant["rounds"] for op in ops or ()
                    if op["op"] == "set_observation_pose"]

        plan = {v["id"]: v for v in demo.plan_variants(document, 3, 3)}
        self.assertEqual(list(plan), ["d-line", "focus-1", "focus-2"])
        self.assertEqual(shifts(plan["d-line"]), [-0.4])
        self.assertEqual(shifts(plan["focus-1"]), [-0.15, 0.05])
        self.assertEqual(shifts(plan["focus-2"]), [-0.3, -0.7])

    def test_the_guard_moves_a_round_that_would_repeat_an_earlier_one(self):
        # a Project without an image plane to refocus: every focus line would be the root's content again
        document = _document("achromatic-imaging")
        document["observations"] = []
        plan = demo.plan_variants(document, 3, 2)
        values = [[op["value"] for op in ops or ()] for v in plan for ops in v["rounds"]]
        self.assertEqual(values[0], [])  # the root is the design as it is
        self.assertTrue(all(values[1:]))  # every other round changes a radius
        self.assertEqual(len({tuple(v) for v in values}), len(values))


@requires_engine
class PlannedContentTests(unittest.TestCase):
    """Every planned version is a Project of its own (``document_sha256``, the content identity ``live run``
    registers), so each run registers a new version under the parent the plan declares."""

    def _files(self, ws: dict, document: dict) -> list[dict]:
        from os_optics_kit.edit_project import apply_edits

        files: list[dict] = []
        for step in ws["attempts"]:
            base = document if step["base"] < 0 else files[step["base"]]
            files.append(base if step["retry"] or not step["ops"]
                         else apply_edits(base, step["ops"], validate=False)["project"])
        return files

    def _check(self, case, document, streams, rounds):
        plan = demo.lens_workstreams(case, document, streams, rounds)
        digests = {ws["id"]: [canonical_digest(f) for f in self._files(ws, document)] for ws in plan}
        new = [d for ws in plan for d, step in zip(digests[ws["id"]], ws["attempts"]) if not step["retry"]]
        self.assertEqual(len(new), len(set(new)), (case, streams, rounds))
        lead = plan[0]["id"]
        for ws in plan:
            for index, step in enumerate(ws["attempts"]):
                mine = digests[ws["id"]][index]
                if step["retry"]:  # the same file again: another attempt of its base's version
                    self.assertEqual(mine, digests[ws["id"]][step["base"]])
                    continue
                parent = step["parent"]
                if case is None or case == demo.DEFAULT_CASE:  # branches name their parent
                    intended = ([ws["id"], index - 1] if index else
                                "root" if ws["id"] == lead else [lead, 0])
                    self.assertEqual(parent, intended, (case, ws["id"], index))
                if isinstance(parent, list):
                    self.assertNotEqual(mine, digests[parent[0]][parent[1]])  # never a retry of its parent

    def test_every_planned_version_has_its_own_content(self):
        for case in demo.DEFAULT_CASES:
            document = _document(case)
            for rounds in (2, 3, 4):
                self._check(case, document, 3, rounds)
                for streams in (1, 2, 3, 4):  # --project with this lens
                    self._check(None, document, streams, rounds)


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
            self.assertEqual((status, json.loads(err)["error"]["code"]), (4, "BAD_ARGUMENT"))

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

    def test_quick_ensemble_cases_versions_and_attempts(self):
        with TempDir() as tmp:
            dest = tmp / "show"
            proc = self._demo(dest, "--exit-when-done")
            out, err = proc.communicate(timeout=240)
            self.assertEqual(proc.returncode, 0, err)
            ready, ended = [json.loads(line) for line in out.splitlines()]
            self.assertEqual((ready["status"], ended["status"]), ("READY", "RUNS_ENDED"))
            self.assertEqual(ready["seats"], {"A1": ["achromat"], "A2": ["zoom"]})
            self.assertEqual(ready["cases"], [{"case": "achromat", "title": "Achromatic objective", "agent": "A1",
                                               "runs": 4},
                                              {"case": "zoom", "title": "Three-group zoom", "agent": "A2",
                                               "runs": 4}])
            designs = dest / "channel" / "designs"
            self.assertFalse((dest / "channel" / "streams").exists())  # nothing writes the old layout

            def read(path: Path) -> dict:
                return json.loads(path.read_text(encoding="utf-8"))

            for case_id, (seat, title) in {"achromat": ("A1", "Achromatic objective"),
                                           "zoom": ("A2", "Three-group zoom")}.items():
                doc = read(designs / case_id / "case.json")
                self.assertEqual((doc["case_id"], doc["title"], doc["created_by"]), (case_id, title, seat))
                for n in range(1, 5):  # four attempts, each ended, each run directory holds its run
                    attempt = read(designs / case_id / "attempts" / f"{n}.json")
                    self.assertEqual(attempt["agent"], seat)
                    self.assertIsNotNone(attempt["changes"])  # every quick run is an edit with its change record
                    self.assertTrue((designs / case_id / "attempts" / f"end-{n}.json").is_file())
                for step in range(1, 5):
                    self.assertTrue((dest / "runs" / case_id / f"r{step}" / "manifest.json").is_file())
            # new file names every revision; one design case each, so identity never follows a file name
            self.assertEqual(sorted(p.name for p in (dest / "projects" / "three-group-zoom").glob("zoom-*.json")
                                    if not p.name.endswith(".changes.json")),
                             ["zoom-1.json", "zoom-2.json", "zoom-3.json"])

            def versions(case_id: str) -> dict:
                folder = designs / case_id / "versions"
                return {p.stem: read(p) for p in folder.glob("*.json") if not p.name.endswith(".project.json")}

            # the achromat's sweep goes back to v2 once: v1 -> v2 -> {v3, v4}
            achromat = versions("achromat")
            self.assertEqual({v: (r["parent"], r["parent_basis"]) for v, r in achromat.items()},
                             {"v1": (None, "root"), "v2": ("v1", "edit-record"), "v3": ("v2", "edit-record"),
                              "v4": ("v2", "explicit")})
            self.assertEqual(achromat["v4"]["label"], "design focus, from v2")
            self.assertEqual(read(designs / "achromat" / "current.json")["version_id"], "v4")
            # the zoom runs its second position twice: one version, two attempts
            zoom = versions("zoom")
            self.assertEqual({v: r["parent"] for v, r in zoom.items()}, {"v1": None, "v2": "v1", "v3": "v2"})
            self.assertEqual([read(designs / "zoom" / "attempts" / f"{n}.json")["version_id"] for n in range(1, 5)],
                             ["v1", "v2", "v2", "v3"])

            runs = {case["case"]: case["runs"] for case in ended["cases"]}
            self.assertEqual({c: [(r["version"], r["attempt"]) for r in rs] for c, rs in runs.items()},
                             {"achromat": [("v1", 1), ("v2", 2), ("v3", 3), ("v4", 4)],
                              "zoom": [("v1", 1), ("v2", 2), ("v2", 3), ("v3", 4)]})
            self.assertEqual([r["created"] for r in runs["zoom"]], [True, True, False, True])
            self.assertTrue(all(r["exit_code"] in (0, 1) for rs in runs.values() for r in rs))
            # the focus sweep ends on the design focus: its last run meets every target
            self.assertEqual(runs["achromat"][-1]["met"], "5/5")
            self.assertEqual(ready["streams"][0]["title"], "Achromatic objective")

            # The history an agent reads back: live case show.
            show = subprocess.run([sys.executable, *KIT, "live", "case", "show", "zoom", "--channel",
                                   str(dest / "channel")], capture_output=True, text=True, encoding="utf-8",
                                  timeout=60)
            self.assertEqual(show.returncode, 0, show.stderr)
            tree = {v["version_id"]: v for v in json.loads(show.stdout)["case"]["versions"]}
            self.assertEqual([a["attempt"] for a in tree["v2"]["attempts"]], [2, 3])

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
