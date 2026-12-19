"""Generate the shared design-tree fixture under docs/design-tree/ with the ``os-optics-kit node`` CLI.

python scripts/design_tree_fixture.py --write      # replace docs/design-tree/{fixture,schemas,fixture-index.json}
python scripts/design_tree_fixture.py --check      # regenerate in a temporary directory, compare bytes (exit 1)
python scripts/design_tree_fixture.py --out DIR    # write the three outputs into DIR instead

The source Projects are catalog-free (a declared Gaussian source, a native singlet of constant index and a declared
64 x 64 pixel LCOS phase modulator) and are built in a temporary directory, together with their Engine runs; both are
deleted afterwards, so the fixture verifies without them. The workspace itself is written only by the Kit CLI
(``node commit``, ``node ref``, ``node checkout``) in child processes, and the schemas are the stdout of
``node schema X``. Every child gets ``SOURCE_DATE_EPOCH`` (a fixed instant plus one minute per call), an empty catalog
store and an unreachable catalog URL, so the bytes depend only on the Engine build, the Kit version and this script.

Fixture (docs/design-tree/README.md describes it for consumers): three branches, 20 nodes.

* ``main``: m01 baseline (root) -> m02 one radius edit -> ... -> m08; m07 has no metrics, m08 records metrics for
  the same Project as m07.
* ``cand-a``: forks from m03; a01..a06 change the lens; a05 records its metrics from a metrics file.
* ``cand-b``: created with ``node ref cand-b <m03> --expect none``; b01..b06 show FILE phase patterns on the LCOS
  (the ``.npy`` beside the Project is a relative resource).

Exit 0 on success (``--check``: identical), 1 when ``--check`` finds a difference, 2 when generation fails.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "design-tree"
FIXTURE = "fixture"
SCHEMAS = "schemas"
INDEX = "fixture-index.json"
OUTPUTS = (FIXTURE, SCHEMAS, INDEX)
STORE = ".os-optics"
SCHEMA_NAMES = ("tree", "node", "event", "artifact")
INDEX_SCHEMA = "os-optics-kit.tree-fixture-index"
#: 2026-01-01T00:00:00Z; each CLI call is one minute later than the previous one (a readable timeline).
SOURCE_DATE_EPOCH = 1767225600
STEP_S = 60
RUN_WORKERS = 4
#: Variables that change what the store writes (testing aids) are never passed to the children.
DROPPED_ENV = ("OS_OPTICS_KIT_TREE_CRASH_AT", "OS_OPTICS_KIT_TREE_ROTATE_BYTES", "OS_OPTICS_KIT_LIVE_CHANNEL")
PATTERN = "slm.npy"
WAVELENGTH_NM = 532.0
IDENTITY = (1.0, 0.0, 0.0, 0.0)


class GenerationError(RuntimeError):
    """A step of the generation failed; the message says which and why."""


# --------------------------------------------------------------------------------------------- source Projects

def _plane(observation_id: str, z_mm: float) -> dict:
    return {"observation_id": observation_id, "medium": "air", "absorbing": False,
            "pose": {"position_mm": [0.0, 0.0, z_mm], "quaternion_wxyz": list(IDENTITY)},
            "aperture": {"shape": "circle", "radius_mm": 12.5, "center_offset_mm": [0.0, 0.0],
                         "obstruction_radius_mm": 0.0}}


def _target(target_id: str, metric: str, observation_id: str, unit: str, **bounds: float) -> dict:
    return {"target_id": target_id, "metric": metric, "observation_id": observation_id, "unit": unit,
            "parameters": [], **bounds}


def base_project() -> dict:
    """A 532 nm Gaussian beam travelling -Z from z = 100 mm to the LCOS at the origin (placed later), back along +Z
    through the singlet L1 (f = 100 mm, n = 1.5) at z = 150 mm to the plane ``focus``; the plane ``pupil`` sits
    before the lens. Engine-built (native singlet), no catalog part."""
    from os_optics.native_library import add_to_project, build_native_model

    laser = {"instance_id": "LASER", "optical_role": "source", "selected_parameters": [], "retained_dofs": [],
             "custom_part": {"custom_part_key": "laser-532", "description": "532 nm TEM00 laser"},
             "nominal_pose": {"position_mm": [0.0, 0.0, 100.0], "quaternion_wxyz": [0.0, 1.0, 0.0, 0.0]},
             "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": WAVELENGTH_NM, "power_w": 0.001,
                              "waist_radius_mm": 1.0, "waist_position_mm": 0.0, "m2": 1.0,
                              "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}
    document: dict[str, Any] = {"schema": "opensci.project", "project_schema_version": "2.0", "components": [laser],
                                "observations": [], "targets": [], "materials": []}
    build = build_native_model("lens.singlet", {
        "model_id": "singlet-L1", "focal_length_mm": "100", "design_wavelength_nm": "532", "diameter_mm": "25",
        "material": {"constant_index": "1.5", "valid_band_nm": ["400", "800"]}, "form": "PLANO_EXIT"})
    document = add_to_project(document, build, instance_id="L1", position_mm=(0.0, 0.0, 150.0),
                              quaternion_wxyz=IDENTITY)
    document["observations"] = [_plane("pupil", 140.0), _plane("focus", 251.0)]
    document["targets"] = [
        _target("spot_radius", "beam_radius_mm", "focus", "mm", maximum=0.03),
        _target("pupil_radius", "beam_radius_mm", "pupil", "mm", minimum=0.9, maximum=1.3),
        _target("waist_offset", "waist_distance_x_mm", "focus", "mm", minimum=-1.0, maximum=1.0),
    ]
    return document


def lcos_model() -> dict:
    """The kit's generic 8 um LCOS template, cut down to 64 x 64 pixels of 0.1 mm (a 4 KiB pattern file)."""
    from os_optics_kit import modulator

    model = copy.deepcopy(modulator.profile("lcos-phase-1920x1200-8um")["model"])
    model["pixel_count"] = [64, 64]
    model["pitch_mm"] = ["0.1", "0.1"]
    return model


def _by(items: list, key: str, ident: str) -> dict:
    for item in items:
        if item.get(key) == ident:
            return item
    raise GenerationError(f"no {key} {ident!r} in the Project")


def _surface(document: dict, index: int) -> dict:
    return _by(document["optical_models"], "model_id", "singlet-L1")["model"]["surfaces"][index]


def set_radius(index: int, radius_mm: str) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        _surface(document, index)["radius_mm"] = radius_mm
    return edit


def move_plane(observation_id: str, z_mm: float) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        _by(document["observations"], "observation_id", observation_id)["pose"]["position_mm"][2] = z_mm
    return edit


def move_lens(z_mm: float) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        _by(document["components"], "instance_id", "L1")["nominal_pose"]["position_mm"][2] = z_mm
    return edit


def set_waist(radius_mm: float) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        _by(document["components"], "instance_id", "LASER")["source_model"]["waist_radius_mm"] = radius_mm
    return edit


def set_bound(target_id: str, key: str, value: float) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        _by(document["targets"], "target_id", target_id)[key] = value
    return edit


def add_target(target: dict) -> Callable[[dict], None]:
    def edit(document: dict) -> None:
        document["targets"].append(target)
    return edit


def blaze(period_px: int) -> list[str]:
    return ["--pattern", "blaze", "--period-px", str(period_px)]


NOTES = {
    "baseline-notes.md": "# Baseline\n\nSinglet f = 100 mm behind a flat LCOS (uniform phase). Goal: a spot radius "
                         "of at most 30 um on the plane `focus`.\n",
    "biconvex-idea.md": "# Candidate A\n\nTry a biconvex singlet: curve the second surface and re-balance the "
                        "first one.\n",
    "steering-plan.md": "# Candidate B\n\nSteer the focus with a blazed phase ramp on the LCOS instead of moving "
                        "the lens. Target: spot centre at u = 0.05 to 0.08 mm.\n",
}

#: One entry per node, in commit order: label, branch, parent label (None: the branch head, or a root), message,
#: Project edits, LCOS pattern arguments, metrics source ("run", "file" or None) and caller-supplied artifacts.
NODES: list[dict[str, Any]] = [
    {"label": "m01", "branch": "main", "message": "baseline: singlet f=100 mm, LCOS showing a uniform phase",
     "artifacts": [("note", "baseline-notes.md")]},
    {"label": "m02", "branch": "main", "message": "L1 S1 radius 49.958995 -> 51.5 mm",
     "edits": [set_radius(0, "51.5")]},
    {"label": "m03", "branch": "main", "message": "focus plane to z=254 mm", "edits": [move_plane("focus", 254.0)]},
    {"label": "m04", "branch": "main", "message": "source waist 1.0 -> 1.2 mm", "edits": [set_waist(1.2)]},
    {"label": "m05", "branch": "main", "message": "L1 to z=155 mm", "edits": [move_lens(155.0)]},
    {"label": "m06", "branch": "main", "message": "focus plane to z=259 mm", "edits": [move_plane("focus", 259.0)]},
    {"label": "m07", "branch": "main", "message": "tighten spot_radius to 20 um (not run yet)",
     "edits": [set_bound("spot_radius", "maximum", 0.02)], "metrics": None},
    {"label": "m08", "branch": "main", "message": "run of m07: metrics for the same Project"},
    {"label": "a01", "branch": "cand-a", "parent": "m03", "message": "biconvex: L1 S2 radius -400 mm",
     "edits": [set_radius(1, "-400")], "artifacts": [("note", "biconvex-idea.md")]},
    {"label": "a02", "branch": "cand-a", "message": "L1 S1 radius 51.5 -> 60 mm", "edits": [set_radius(0, "60")]},
    {"label": "a03", "branch": "cand-a", "message": "focus plane to z=252 mm", "edits": [move_plane("focus", 252.0)]},
    {"label": "a04", "branch": "cand-a", "message": "source waist 1.0 -> 0.95 mm", "edits": [set_waist(0.95)]},
    {"label": "a05", "branch": "cand-a", "message": "L1 S1 radius 60 -> 58 mm; metrics from a file",
     "edits": [set_radius(0, "58")], "metrics": "file"},
    {"label": "a06", "branch": "cand-a", "message": "focus plane to z=251.5 mm",
     "edits": [move_plane("focus", 251.5)]},
    {"label": "b01", "branch": "cand-b", "message": "LCOS blaze, period 8 px; steering target",
     "edits": [add_target(_target("spot_u", "position_u_mm", "focus", "mm", minimum=0.05, maximum=0.08))],
     "pattern": blaze(8), "artifacts": [("report", "steering-plan.md")]},
    {"label": "b02", "branch": "cand-b", "message": "blaze period 16 px", "pattern": blaze(16)},
    {"label": "b03", "branch": "cand-b", "message": "blaze period 4 px", "pattern": blaze(4)},
    {"label": "b04", "branch": "cand-b", "message": "vortex, charge 1", "pattern": ["--pattern", "vortex",
                                                                                     "--charge", "1"]},
    {"label": "b05", "branch": "cand-b", "message": "blaze period 7 px", "pattern": blaze(7)},
    {"label": "b06", "branch": "cand-b", "message": "focus plane to z=255 mm", "edits": [move_plane("focus", 255.0)]},
]
#: cand-b starts at this node (``node ref``); its first commit takes the branch head as parent.
CAND_B_BASE = "m03"
#: The single-field radius edit (exactly one pointer between these two nodes).
ONE_RADIUS_EDIT = ("m01", "m02")


# --------------------------------------------------------------------------------------------- child processes

class Runner:
    """Runs ``python -m os_optics_kit`` / ``python -m os_optics`` children with a fixed, offline environment."""

    def __init__(self, temp: Path):
        self.temp = temp
        self.calls = 0
        catalog = temp / "catalog"
        catalog.mkdir()
        env = {key: value for key, value in os.environ.items() if key not in DROPPED_ENV}
        tools = str(ROOT / "tools")
        env["PYTHONPATH"] = tools + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
                   OPENSCI_CATALOG_DIR=str(catalog), OPENSCI_CATALOG_CHECK_INTERVAL="0",
                   OPENSCI_CATALOG_URL="http://127.0.0.1:9/api/v1/catalog")
        self.env = env

    def next_env(self) -> dict:
        """The environment of the next child: ``SOURCE_DATE_EPOCH`` one step later than the previous one."""
        env = dict(self.env)
        env["SOURCE_DATE_EPOCH"] = str(SOURCE_DATE_EPOCH + STEP_S * self.calls)
        self.calls += 1
        return env

    def run(self, module: str, args: list[str], cwd: Path, *, ok=(0,), env=None) -> subprocess.CompletedProcess:
        argv = [sys.executable, "-m", module, *args]
        done = subprocess.run(argv, cwd=cwd, env=env or self.next_env(), capture_output=True, stdin=subprocess.DEVNULL)
        if done.returncode not in ok:
            shown = " ".join(["python", "-m", module, *args])
            raise GenerationError(f"{shown} exited {done.returncode}: "
                                  f"{done.stderr.decode('utf-8', 'replace').strip()[-2000:]}")
        return done

    def kit(self, args: list[str], cwd: Path) -> dict:
        """A Kit command whose stdout is one JSON document."""
        done = self.run("os_optics_kit", args, cwd)
        try:
            return json.loads(done.stdout.decode("utf-8"))
        except ValueError as exc:
            raise GenerationError(f"os-optics-kit {' '.join(args[:2])}: stdout is not JSON ({exc})") from exc

    def node(self, args: list[str], workspace: Path, cwd: Path) -> dict:
        """A ``node`` command on the workspace-wide tree ``<workspace>/.os-optics`` (``--requirement none``): the
        fixture is that layout, not a requirement's ``.os-optics/designs/<id>``."""
        return self.kit(["node", *args, "--workspace", str(workspace), "--requirement", "none"], cwd)


# --------------------------------------------------------------------------------------------- generation

def _write_json(path: Path, document: Any) -> None:
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def build_inputs(runner: Runner, inputs: Path) -> dict[str, Path]:
    """One directory per node with ``project.json`` (and the LCOS pattern file when it shows one)."""
    shared = inputs / "_base"
    shared.mkdir(parents=True)
    _write_json(shared / "base.json", base_project())
    _write_json(shared / "lcos.json", lcos_model())
    folders: dict[str, Path] = {}
    documents: dict[str, dict] = {}
    previous: dict[str, str] = {}
    for spec in NODES:
        label, branch = spec["label"], spec["branch"]
        folder = inputs / label
        folder.mkdir()
        parent = spec.get("parent") or previous.get(branch) or (CAND_B_BASE if branch == "cand-b" else None)
        if parent is None:  # the root: place the LCOS (uniform phase) into the base Project
            runner.kit(["modulator", "place", str(shared / "base.json"), "--instance-id", "SLM",
                        "--model", str(shared / "lcos.json"), "--out", str(folder / "project.json")], folder)
            document = json.loads((folder / "project.json").read_text(encoding="utf-8"))
        else:
            document = copy.deepcopy(documents[parent])
            for resource in folders[parent].glob("*.npy"):
                shutil.copyfile(resource, folder / resource.name)
        for edit in spec.get("edits", ()):
            edit(document)
        _write_json(folder / "project.json", document)
        if spec.get("pattern"):
            runner.kit(["modulator", "set-pattern", "project.json", "--instance-id", "SLM", *spec["pattern"],
                        "--levels", "256", "--response", "model", "--wavelength-nm", "532",
                        "--pattern-file", PATTERN, "--overwrite"], folder)
            document = json.loads((folder / "project.json").read_text(encoding="utf-8"))
        for role_file in spec.get("artifacts", ()):
            (folder / role_file[1]).write_text(NOTES[role_file[1]], encoding="utf-8", newline="\n")
        folders[label], documents[label] = folder, document
        previous[branch] = label
    return folders


def run_engine(runner: Runner, folders: dict[str, Path], runs: Path) -> dict[str, Path]:
    """``os-optics project run`` for every node with metrics, a few at a time. A run whose targets are not all met
    (exit 1) or are partly outside the model (exit 2) is still a complete run."""
    wanted = [spec["label"] for spec in NODES if spec.get("metrics", "run") is not None]
    envs = {label: runner.next_env() for label in wanted}  # allocated in order: deterministic
    runs.mkdir()

    def one(label: str) -> Path:
        out = runs / label
        runner.run("os_optics", ["project", "run", "project.json", "--out-dir", str(out)], folders[label],
                   ok=(0, 1, 2), env=envs[label])
        if not (out / "manifest.json").is_file():
            raise GenerationError(f"the run of {label} wrote no manifest.json")
        return out

    with ThreadPoolExecutor(max_workers=RUN_WORKERS) as pool:
        return dict(zip(wanted, pool.map(one, wanted)))


def metrics_file(run: Path, folder: Path) -> Path:
    """A metrics file (``node commit --metrics``) from a run's targets: what an external evaluator would supply."""
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    result = json.loads((run / "simulation_result.json").read_text(encoding="utf-8"))
    items = []
    for target in result["targets"]:
        bounds = {key: target[key] for key in ("minimum", "maximum") if target.get(key) is not None}
        items.append({"id": target["target_id"], "metric": target["metric"], "value": target["value"],
                      "unit": target["unit"], "bounds": bounds or None, "value_kind": "EXACT",
                      "value_basis": {"source": "metrics file written from an Engine run"},
                      "assessment": target["assessment"]})
    engine = manifest["engine_run"]
    document = {"project_hash": manifest["project"]["project_hash"]["digest"],
                "engine_build_id": engine["engine_build_id"], "catalog_version": manifest.get("catalog_version"),
                "engine_input_hash": engine["input_hash"]["digest"], "metrics": items}
    path = folder / "metrics.json"
    _write_json(path, document)
    return path


def commit_all(runner: Runner, workspace: Path, folders: dict[str, Path], runs: dict[str, Path]) -> dict[str, str]:
    ids: dict[str, str] = {}
    branches: set[str] = set()
    for spec in NODES:
        label, branch = spec["label"], spec["branch"]
        folder = folders[label]
        if branch == "cand-b" and branch not in branches:
            moved = runner.node(["ref", branch, ids[CAND_B_BASE], "--expect", "none"], workspace, folder)
            _expect(moved, f"node ref {branch}")
        branches.add(branch)
        args = ["commit", "project.json", "--branch", branch, "-m", spec["message"]]
        if spec.get("parent"):
            args += ["--parent", ids[spec["parent"]]]
        source = spec.get("metrics", "run")
        if source == "run":
            args += ["--run", str(runs[label])]
        elif source == "file":
            args += ["--metrics", metrics_file(runs[label], folder).name]
        for role, name in spec.get("artifacts", ()):
            args += ["--artifact", f"{role}={name}"]
        done = runner.node(args, workspace, folder)
        _expect(done, f"node commit {label}")
        if not (done.get("created") and done.get("ref_updated")):
            raise GenerationError(f"node commit {label} did not create a node and move {branch}: {done}")
        ids[label] = done["node_id"]
    # Repeating the last commit changes nothing (same node_id, no event).
    last = NODES[-1]
    again = runner.node(["commit", "project.json", "--branch", last["branch"], "-m", last["message"],
                         "--run", str(runs[last["label"]])], workspace, folders[last["label"]])
    if again.get("node_id") != ids[last["label"]] or again.get("created") or again.get("ref_updated"):
        raise GenerationError(f"repeating the commit of {last['label']} was not idempotent: {again}")
    return ids


def _expect(document: dict, what: str) -> None:
    if document.get("status") != "COMPLETED":
        raise GenerationError(f"{what}: {document}")


def checkout_and_verify(runner: Runner, workspace: Path, temp: Path, ids: dict[str, str]) -> dict[str, dict]:
    """With the runs and inputs gone: check out cand-b (its pattern file restored beside the output) and main from
    new processes, then show every node (re-hashing its object, evidence and resources)."""
    shown: dict[str, dict] = {}
    for branch in ("cand-b", "main"):
        out = temp / "checkout" / branch / "project.json"
        out.parent.mkdir(parents=True)
        done = runner.node(["checkout", branch, "--out", str(out)], workspace, out.parent)
        _expect(done, f"node checkout {branch}")
        for resource in done.get("resources") or ():
            if not (out.parent / resource["path"]).is_file():
                raise GenerationError(f"node checkout {branch} did not restore {resource['path']}")
    for label, node_id in ids.items():
        document = runner.node(["show", node_id], workspace, temp)
        if not (document.get("verification") or {}).get("ok"):
            raise GenerationError(f"node show {label}: verification failed: {document.get('verification')}")
        shown[label] = document
    return shown


def _node(document: dict) -> dict:
    """The node document in ``node show`` output (its members at the top level, or under ``node``)."""
    return document["node"] if isinstance(document.get("node"), dict) else document


def _identity(document: dict) -> dict:
    return _node(document)["identity"]


def fixture_index(ids: dict[str, str], shown: dict[str, dict], store: Path) -> dict:
    labels = {node_id: label for label, node_id in ids.items()}
    refs = {path.name: path.read_text(encoding="utf-8").strip() for path in sorted((store / "refs" / "heads").iterdir())}
    first = _identity(shown[NODES[0]["label"]])
    nodes = {}
    for spec in NODES:
        identity = _identity(shown[spec["label"]])
        metrics = identity.get("metrics")
        nodes[spec["label"]] = {
            "node_id": ids[spec["label"]], "branch": spec["branch"],
            "parents": [labels.get(parent, parent) for parent in identity["parents"]],
            "message": spec["message"], "project_hash": identity["project"]["hash"],
            "changes": len(identity["edit"]["changes"]),
            "metrics": None if metrics is None else {"source": metrics["provenance"]["source"],
                                                     "items": len(metrics["items"])},
            "artifacts": sorted({artifact["role"] for artifact in identity["artifacts"]}),
            "resources": [resource["path"] for resource in identity["resources"]],
        }
        if identity["engine"] != first["engine"] or identity["catalog"] != first["catalog"]:
            raise GenerationError(f"{spec['label']} has another engine or catalog identity than {NODES[0]['label']}")
    before, after = ONE_RADIUS_EDIT
    changes = _identity(shown[after])["edit"]["changes"]
    if len(changes) != 1 or not changes[0]["pointer"].endswith("/radius_mm"):
        raise GenerationError(f"{after} should change exactly one radius; it changes {changes}")
    events = [json.loads(line) for line in (store / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    files = [path for path in store.rglob("*") if path.is_file()]
    return {
        "schema": INDEX_SCHEMA, "schema_version": 1,
        "workspace": FIXTURE, "store": f"{FIXTURE}/{STORE}", "generator": "scripts/design_tree_fixture.py",
        "source_date_epoch": SOURCE_DATE_EPOCH,
        "engine": first["engine"], "catalog": first["catalog"],
        "kit_version": (_node(shown[NODES[0]["label"]]).get("recorded") or {}).get("kit_version"),
        "head": (store / "refs" / "HEAD").read_text(encoding="utf-8").strip(),
        "branches": {name: labels.get(node_id, node_id) for name, node_id in refs.items()},
        "branch_heads": refs,
        "counts": {"branches": len(refs), "nodes": len(ids),
                   "nodes_with_metrics": sum(1 for entry in nodes.values() if entry["metrics"]),
                   "objects": sum(1 for path in files if path.parent.parent.name == "objects"),
                   "artifacts": sum(1 for path in files if path.parent.parent.name == "artifacts"),
                   "events": len(events),
                   "events_by_type": {kind: sum(1 for event in events if event["type"] == kind)
                                      for kind in sorted({event["type"] for event in events})}},
        "examples": {
            "one_radius_edit": {"a": before, "b": after, "pointer": changes[0]["pointer"]},
            "siblings": {"base": CAND_B_BASE, "a": "a01", "b": "b01"},
            "same_project": {"a": "m07", "b": "m08"},
            "no_metrics": "m07", "metrics_file": "a05", "indeterminate_metrics": "b04",
            "relative_resource": {"node": "b01", "path": PATTERN},
            "caller_artifacts": {"m01": "note", "a01": "note", "b01": "report"},
        },
        "nodes": nodes,
    }


def check_portable(out: Path, temp: Path) -> None:
    """No machine path, user or host name in any output file."""
    needles = set()
    for path in (temp, Path.home()):
        needles |= {str(path), path.as_posix(), json.dumps(str(path))[1:-1]}
    try:
        names = [getpass.getuser(), socket.gethostname()]
    except Exception:  # noqa: BLE001 - no user name in this environment
        names = [socket.gethostname()]
    needles |= {name for name in names if len(name) >= 4}  # a shorter name matches ordinary text
    found = []
    for path in sorted(out.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            for needle in needles:
                if needle and needle.encode("utf-8") in data:
                    found.append(f"{path.relative_to(out).as_posix()}: {needle!r}")
    if found:
        raise GenerationError("machine-specific text in the outputs: " + "; ".join(found))


def generate(out: Path) -> dict:
    """Write the three outputs into ``out`` (which must not hold them yet); return a summary."""
    started = time.monotonic()
    temp = Path(tempfile.mkdtemp(prefix="design-tree-")).resolve()
    try:
        runner = Runner(temp)
        folders = build_inputs(runner, temp / "inputs")
        runs = run_engine(runner, folders, temp / "runs")
        workspace = out / FIXTURE
        workspace.mkdir(parents=True)
        ids = commit_all(runner, workspace, folders, runs)
        shutil.rmtree(temp / "runs")
        shutil.rmtree(temp / "inputs")
        shown = checkout_and_verify(runner, workspace, temp, ids)
        store = workspace / STORE
        leftovers = [path for path in (store / "tmp").rglob("*")] if (store / "tmp").exists() else []
        if leftovers:
            raise GenerationError(f"the store's tmp/ is not empty: {[p.name for p in leftovers]}")
        schemas = out / SCHEMAS
        schemas.mkdir()
        for name in SCHEMA_NAMES:
            stdout = runner.run("os_optics_kit", ["node", "schema", name], temp).stdout
            (schemas / f"{name}.schema.json").write_bytes(stdout.rstrip(b"\r\n") + b"\n")
        index = fixture_index(ids, shown, store)
        _write_json(out / INDEX, index)
        check_portable(out, temp)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return {"nodes": len(ids), "branches": index["counts"]["branches"], "events": index["counts"]["events"],
            "engine": index["engine"], "seconds": round(time.monotonic() - started, 1)}


def files_of(root: Path) -> dict[str, bytes]:
    """Relative POSIX path -> bytes of every output file under ``root`` (directories alone are not compared: Git
    keeps no empty directory such as the store's ``tmp/``)."""
    result = {}
    for name in OUTPUTS:
        path = root / name
        if path.is_file():
            result[name] = path.read_bytes()
        elif path.is_dir():
            for item in sorted(path.rglob("*")):
                if item.is_file():
                    result[item.relative_to(root).as_posix()] = item.read_bytes()
    return result


def differences(expected: dict[str, bytes], actual: dict[str, bytes]) -> list[str]:
    found = []
    for name in sorted(set(expected) | set(actual)):
        if name not in actual:
            found.append(f"missing in the committed fixture: {name}")
        elif name not in expected:
            found.append(f"not generated (stale): {name}")
        elif expected[name] != actual[name]:
            found.append(f"differs: {name} (generated sha256 {hashlib.sha256(expected[name]).hexdigest()[:12]}, "
                         f"committed {hashlib.sha256(actual[name]).hexdigest()[:12]})")
    return found


def replace_outputs(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in OUTPUTS:
        path = target / name
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        if (source / name).is_dir():
            shutil.copytree(source / name, path)
        else:
            shutil.copyfile(source / name, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help=f"replace the outputs in {DOCS.relative_to(ROOT).as_posix()}")
    mode.add_argument("--check", action="store_true", help="regenerate in a temporary directory and compare bytes")
    mode.add_argument("--out", type=Path, help="write the outputs into this directory instead")
    args = parser.parse_args(argv)
    staging = Path(tempfile.mkdtemp(prefix="design-tree-out-")).resolve()
    try:
        summary = generate(staging)
        if args.check:
            found = differences(files_of(staging), files_of(DOCS))
            print(json.dumps({"status": "DIFFERENT" if found else "IDENTICAL", "differences": found, **summary}))
            return 1 if found else 0
        target = DOCS if args.write else args.out
        replace_outputs(staging, target)
        print(json.dumps({"status": "WRITTEN", "out": target.as_posix() if args.out else
                          DOCS.relative_to(ROOT).as_posix(), **summary}))
        return 0
    except GenerationError as exc:
        print(json.dumps({"status": "FAILED", "message": str(exc)}), file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
