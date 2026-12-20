"""Shared helpers of the design-tree tests (#137): workspaces, Projects, a CLI runner, a store consistency check and a
small JSON-Schema validator.

The tests are written from the A1 specification (store layout, CLI and Python API), not from the implementation:

* a workspace is a directory holding ``.os-optics/`` (``VERSION``, ``lock``, ``objects/``, ``nodes/``, ``refs/``,
  ``artifacts/``, ``events.jsonl``, ``events/``, ``tmp/``): the workspace-wide tree. A fresh workspace now starts a
  requirement on its first commit (``.os-optics/designs/<id>/``, tests/test_tree_requirement.py), so the tests of the
  store's mechanics name the workspace-wide tree these helpers read: ``run_node`` passes ``--requirement none`` and
  ``wide`` is the Python API with ``requirement=None``. A tree created now starts with solution ``s1`` and gets its
  HEAD with its first node (``make_store`` writes a tree as an earlier kit left it: HEAD names ``main``);
* ``node_id = canonical_digest(identity)``; refs hold ``<node_id>\\n``; HEAD ``ref: refs/heads/<branch>\\n`` or a node id;
* events are ``{"schema": "os-optics-kit.tree.event", "v": 1, "seq", "t", "type", ...}`` lines, gap-free ``seq``.

Engine-free helpers build *synthetic* nodes (a fake Project hash and arbitrary object bytes: the store's engine-free
checks are the node identity digest and the object's sha256) so the store's lock, refs, events, recovery and gc run
without ``os_optics``. Engine helpers build catalog-free Projects (``workflow_fixtures.expander``) and a small DMD
Project with a FILE modulator pattern written with NumPy and bound by its SHA-256.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from tests.workflow_fixtures import KIT, ROOT, expander

STORE = ".os-optics"
NODE_SCHEMA = "os-optics-kit.tree.node"
EVENT_SCHEMA = "os-optics-kit.tree.event"
TREE_SCHEMA = "os-optics-kit.tree"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CRASH_EXIT = 86
CRASH_ENV = "OS_OPTICS_KIT_TREE_CRASH_AT"
ROTATE_ENV = "OS_OPTICS_KIT_TREE_ROTATE_BYTES"
#: the edited numeric field of the expander Project: the clear radius of the first observation plane
RADIUS_POINTER = "/observations/0/aperture/radius_mm"
SCRATCH_ENV = "OS_OPTICS_KIT_TREE_TEST_SCRATCH"


# --------------------------------------------------------------------------------------------- scratch / temp

class Scratch:
    """A temporary directory (removed afterwards), resolved like ``workflow_fixtures.TempDir``. Under ``TMPDIR`` like
    every temporary directory, so a heavy run can be pointed at a large disk."""

    def __init__(self, prefix="kit-tree-"):
        self.prefix = prefix

    def __enter__(self) -> Path:
        self._dir = tempfile.TemporaryDirectory(prefix=self.prefix, ignore_cleanup_errors=True)
        self.path = Path(self._dir.name).resolve()
        return self.path

    def __exit__(self, *exc):
        self._dir.cleanup()


def canonical_json(value) -> str:
    """The Kit's canonical JSON (``workflow_common.canonical_json``): sorted keys, compact, ASCII."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def canonical_digest(value) -> str:
    return hashlib.sha256(canonical_json(value).encode("ascii")).hexdigest()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------------- CLI

def child_env(extra=None, drop=(CRASH_ENV, ROTATE_ENV, "SOURCE_DATE_EPOCH")) -> dict:
    """This process's environment for a child (no inherited crash/rotation testing aid), plus ``extra``."""
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.setdefault("OPENSCI_CATALOG_CHECK_INTERVAL", "0")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    for key, value in (extra or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = str(value)
    return env


def _json_or_text(text):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


#: ``--requirement none``: the workspace-wide tree ``<workspace>/.os-optics`` (module docstring).
WIDE = "none"


class _Wide:
    """``os_optics_kit.tree`` with ``requirement=None`` on every operation: the workspace-wide tree, by name."""

    def __getattr__(self, name):
        from os_optics_kit import tree

        value = getattr(tree, name)
        if not callable(value) or isinstance(value, type) or name in ("schema", "open_store"):
            return value
        return lambda *args, **kwargs: value(*args, **{"requirement": None, **kwargs})


wide = _Wide()


def _node_argv(args, workspace, requirement):
    argv = [sys.executable, *KIT, "node", *[str(a) for a in args]]
    if workspace is not None:
        argv += ["--workspace", str(workspace)]
    if requirement is not None:
        argv += ["--requirement", str(requirement)]
    return argv


def run_node(*args, workspace=None, cwd=None, env=None, timeout=300, requirement=WIDE):
    """``python -m os_optics_kit node ARGS... [--workspace W] --requirement none`` in a new process: the
    workspace-wide tree (``requirement=None``: leave the option out, the bound or current requirement).

    Returns ``(exit code, stdout parsed as JSON or None/text, stderr parsed as JSON or None/text)``."""
    argv = _node_argv(args, workspace, requirement)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=str(cwd or ROOT),
                          env=child_env(env), stdin=subprocess.DEVNULL)
    return done.returncode, _json_or_text(done.stdout), _json_or_text(done.stderr)


def run_node_raw(*args, workspace=None, cwd=None, env=None, timeout=300, requirement=WIDE):
    argv = _node_argv(args, workspace, requirement)
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=str(cwd or ROOT),
                          env=child_env(env), stdin=subprocess.DEVNULL)


def error_of(stderr) -> dict:
    """The ``error`` object of a refusal printed on stderr (exit 4)."""
    if isinstance(stderr, dict) and isinstance(stderr.get("error"), dict):
        return stderr["error"]
    raise AssertionError(f"no JSON error document on stderr: {stderr!r}")


def run_python(script_text: str, *args, env=None, cwd=None, timeout=600):
    """Run ``script_text`` as a script file in a new process (Windows-safe: no fork, no ``-c`` quoting)."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as handle:
        handle.write(script_text)
        script = handle.name
    try:
        return subprocess.run([sys.executable, script, *[str(a) for a in args]], capture_output=True, text=True,
                              timeout=timeout, cwd=str(cwd or ROOT), env=child_env(env), stdin=subprocess.DEVNULL)
    finally:
        os.unlink(script)


# --------------------------------------------------------------------------------------------- workspaces

def store_dir(workspace) -> Path:
    return Path(workspace) / STORE


def make_store(workspace) -> Path:
    """An empty v1 store written by hand from the published layout (no Kit code)."""
    root = store_dir(workspace)
    for sub in ("objects", "nodes", "refs/heads", "artifacts", "events", "tmp"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "VERSION").write_bytes(b'{"schema":"os-optics-kit.tree","schema_version":1}\n')
    (root / "refs" / "HEAD").write_bytes(b"ref: refs/heads/main\n")
    (root / "lock").touch()
    return root


def object_path(workspace, project_hash) -> Path:
    return store_dir(workspace) / "objects" / project_hash[:2] / f"{project_hash}.json"


def node_path(workspace, node_id) -> Path:
    return store_dir(workspace) / "nodes" / f"{node_id}.json"


def artifact_path(workspace, digest, ext) -> Path:
    return store_dir(workspace) / "artifacts" / digest[:2] / f"{digest}.{ext}"


def ref_path(workspace, branch) -> Path:
    return store_dir(workspace) / "refs" / "heads" / branch


def read_ref(workspace, branch):
    path = ref_path(workspace, branch)
    return path.read_text(encoding="ascii")[:-1] if path.is_file() else None


def read_head(workspace) -> str:
    return (store_dir(workspace) / "refs" / "HEAD").read_text(encoding="ascii")


def write_ref(workspace, branch, node_id):
    path = ref_path(workspace, branch)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"{node_id}\n".encode("ascii"))


def read_node(workspace, node_id) -> dict:
    return json.loads(node_path(workspace, node_id).read_bytes())


def age(path, seconds):
    """Set ``path``'s mtime ``seconds`` into the past."""
    t = os.path.getmtime(path) - seconds
    os.utime(path, (t, t))


def age_store(workspace, seconds=7200.0):
    """Age every file under objects/, nodes/, artifacts/ and tmp/ (gc grace tests)."""
    for sub in ("objects", "nodes", "artifacts", "tmp"):
        for path in (store_dir(workspace) / sub).rglob("*"):
            if path.is_file():
                age(path, seconds)


# --------------------------------------------------------------------------------------------- synthetic nodes

class Synthetic:
    """Engine-free nodes written straight into a hand-made store: a Project object (arbitrary JSON bytes, a fake but
    well-formed 64-hex Project hash) and an optional artifact per node."""

    def __init__(self, workspace):
        self.workspace = Path(workspace)
        self.root = make_store(self.workspace)
        self.counter = 0

    def object(self, label: str) -> dict:
        data = (json.dumps({"synthetic": label}, sort_keys=True, indent=2) + "\n").encode("ascii")
        project_hash = sha256(b"osc1-fake:" + data)
        path = object_path(self.workspace, project_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"hash": project_hash, "sha256": sha256(data), "size": len(data)}

    def artifact(self, data: bytes, role="notes", ext="txt", name="notes.txt") -> dict:
        digest = sha256(data)
        path = artifact_path(self.workspace, digest, ext)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"role": role, "sha256": digest, "size": len(data), "ext": ext, "name": name}

    def node(self, label: str, parents=(), *, project=None, artifacts=(), message=None) -> str:
        project = project or self.object(label)
        identity = {
            "parents": list(parents),
            "project": project,
            "edit": {"message": message if message is not None else label,
                     "base": parents[0] if parents else None, "changes": []},
            "metrics": None,
            "engine": {"version": "0.0.0", "build_id": "0.0.0+synthetic"},
            "catalog": {"pinned_version": None, "active_version": None, "active_sha256": None},
            "artifacts": sorted(artifacts, key=lambda a: (a["role"], a["sha256"], a["name"])),
            "resources": [],
        }
        node_id = canonical_digest(identity)
        document = {"schema": NODE_SCHEMA, "schema_version": 1, "node_id": node_id, "identity": identity,
                    "recorded": {"t": "2026-12-11T00:00:00Z", "host": None, "pid": None, "kit_version": "0"}}
        path = node_path(self.workspace, node_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((json.dumps(document, sort_keys=True, indent=2) + "\n").encode("ascii"))
        return node_id

    def chain(self, n, label="c", parent=None) -> list[str]:
        ids = []
        for i in range(n):
            parent = self.node(f"{label}{i}", [parent] if parent else [])
            ids.append(parent)
        return ids


# --------------------------------------------------------------------------------------------- events

def raw_event_files(workspace) -> list[Path]:
    """Rotated segments in name order, then the current ``events.jsonl``."""
    root = store_dir(workspace)
    files = sorted((root / "events").glob("*.jsonl")) if (root / "events").is_dir() else []
    if (root / "events.jsonl").is_file():
        files.append(root / "events.jsonl")
    return files


def raw_events(workspace, *, allow_partial=False) -> list[dict]:
    """Every complete event line of every segment (file order). A last line without ``\\n`` raises unless
    ``allow_partial``."""
    events = []
    for path in raw_event_files(workspace):
        data = path.read_bytes()
        if data and not data.endswith(b"\n") and not allow_partial:
            raise AssertionError(f"{path.name} ends in a partial line: {data[-80:]!r}")
        lines = data.split(b"\n")
        complete = lines[:-1]
        for line in complete:
            events.append(json.loads(line))
    return events


def check_segments(workspace) -> list[dict]:
    """Rotated segments are named by their first seq (``%020d``) and hold contiguous seqs; returns all events."""
    events = []
    root = store_dir(workspace)
    for path in raw_event_files(workspace):
        part = raw_events_of(path)
        if path.parent == root / "events":
            assert re.fullmatch(r"\d{20}\.jsonl", path.name), path.name
            assert part, f"empty segment {path.name}"
            assert int(path.stem) == part[0]["seq"], (path.name, part[0]["seq"])
        seqs = [e["seq"] for e in part]
        assert seqs == list(range(seqs[0], seqs[0] + len(seqs))) if seqs else True, (path.name, seqs)
        events += part
    return events


def raw_events_of(path) -> list[dict]:
    data = Path(path).read_bytes()
    assert not data or data.endswith(b"\n"), f"{Path(path).name} ends in a partial line"
    return [json.loads(line) for line in data.split(b"\n")[:-1]]


# --------------------------------------------------------------------------------------------- consistency

def valid_node_file(workspace, node_id) -> dict:
    """The node document, after the engine-free validation of section 2 (raises AssertionError)."""
    path = node_path(workspace, node_id)
    assert path.is_file(), f"node {node_id} missing"
    document = json.loads(path.read_bytes())
    assert document["schema"] == NODE_SCHEMA and document["schema_version"] == 1, path
    assert document["node_id"] == node_id == canonical_digest(document["identity"]), path
    return document


def closure(workspace, node_id) -> set[str]:
    seen, todo = set(), [node_id]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        todo += valid_node_file(workspace, current)["identity"]["parents"]
    return seen


def check_node_blobs(workspace, node_id):
    """The node's object and every artifact exist and match their recorded sha256 and size (engine-free)."""
    identity = valid_node_file(workspace, node_id)["identity"]
    project = identity["project"]
    data = object_path(workspace, project["hash"]).read_bytes()
    assert sha256(data) == project["sha256"] and len(data) == project["size"], f"object of {node_id}"
    for artifact in identity["artifacts"]:
        data = artifact_path(workspace, artifact["sha256"], artifact["ext"]).read_bytes()
        assert sha256(data) == artifact["sha256"] and len(data) == artifact["size"], f"artifact of {node_id}"


def branches(workspace) -> dict[str, str]:
    heads = store_dir(workspace) / "refs" / "heads"
    out = {}
    for path in sorted(heads.iterdir()) if heads.is_dir() else ():
        if path.name.startswith(".") or not path.is_file():
            continue
        text = path.read_text(encoding="ascii")
        assert text.endswith("\n") and HEX64.match(text[:-1]), f"ref {path.name}: {text!r}"
        out[path.name] = text[:-1]
    return out


def check_consistent(workspace, *, blobs=True, recovered=True) -> list[dict]:
    """The store's consistent view (section 5/8 invariants). With ``recovered``: no ``tmp/intent.json`` and no partial
    last event line. Returns the events (all segments, in order)."""
    root = store_dir(workspace)
    if recovered:
        assert not (root / "tmp" / "intent.json").exists(), "tmp/intent.json was not consumed"
    refs = branches(workspace)
    for branch, node_id in refs.items():
        for member in closure(workspace, node_id):
            if blobs:
                check_node_blobs(workspace, member)
    head = read_head(workspace)
    assert head.endswith("\n"), head
    if head.startswith("ref: refs/heads/"):
        assert re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,62}", head[len("ref: refs/heads/"):-1]), head
    else:
        assert HEX64.match(head[:-1]), head
        closure(workspace, head[:-1])
    events = check_segments(workspace) if recovered else raw_events(workspace, allow_partial=True)
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1)), f"event seqs not gap-free 1..N: {seqs}"
    for event in events:
        assert event["schema"] == EVENT_SCHEMA and event["v"] == 1 and isinstance(event["type"], str), event
    return events


def ref_events(events) -> list[dict]:
    return [e for e in events if e["type"] in ("commit", "ref")]


# --------------------------------------------------------------------------------------------- Projects

def radius_project(radius_mm=12.5, focus_max_mm=0.02, **expander_args) -> dict:
    """The catalog-free expander Project with the first observation plane's clear radius set (one numeric field)."""
    document = expander(max_spot_mm=focus_max_mm, **expander_args)
    document["observations"][0]["aperture"]["radius_mm"] = radius_mm
    return document


def write_json(path, document) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    return path


def run_project(project_path, run_dir) -> Path:
    """Run the Project with the Engine (in-process) into ``run_dir``."""
    from os_optics.local import json_api

    reply = json_api.run_project(str(project_path), output_dir=str(run_dir))
    assert reply.get("ok"), reply
    return Path(run_dir)


def project_facts(project_path) -> dict:
    """osc1 hash and the canonical object bytes a run writes (``RUN/project.json``)."""
    from os_optics.local import load_project
    from os_optics.optical_view import canonical_json_bytes

    project = load_project(str(project_path))
    return {"hash": project.content_hash(), "bytes": canonical_json_bytes(project.payload()),
            "payload": project.payload()}


DMD_CASE = ROOT / "cases" / "dmd-diffraction-orders" / "project.json"
PATTERN_NAME = "stripes.npy"


def dmd_project(folder, *, pixels=(16, 8), write_pattern=True) -> tuple[Path, dict]:
    """The dmd-diffraction-orders case Project shrunk to ``pixels`` mirrors, with a FILE BINARY pattern
    ``stripes.npy`` written with NumPy beside it and bound by its SHA-256. Returns (project path, facts) where facts
    holds ``pattern`` bytes, ``sha256``, ``pointer`` of the pattern member."""
    import numpy as np

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    document = json.loads(DMD_CASE.read_text(encoding="utf-8"))
    nx, ny = pixels
    (model,) = document["optical_models"]
    model["model"]["pixel_count"] = [nx, ny]
    half = [f"{0.00756 * nx / 2:.5f}", f"{0.00756 * ny / 2:.5f}"]
    model["model"]["edge_half_widths_mm"] = half
    model["design_geometry"]["half_extents_mm"] = [*half, "1"]
    stripes = (np.arange(nx) % 2).astype(np.uint8)
    pattern_path = folder / PATTERN_NAME
    np.save(pattern_path, np.broadcast_to(stripes, (ny, nx)).copy())
    data = pattern_path.read_bytes()
    if not write_pattern:
        pattern_path.unlink()
    pointer = None
    for index, component in enumerate(document["components"]):
        if component.get("modulator_pattern"):
            component["modulator_pattern"]["file_name"] = PATTERN_NAME
            component["modulator_pattern"]["sha256"] = sha256(data)
            pointer = f"/components/{index}/modulator_pattern"
    project = write_json(folder / "project.json", document)
    return project, {"pattern": data, "sha256": sha256(data), "pointer": pointer, "document": document}


def metrics_file(path, project_hash, items, **extra) -> Path:
    document = {"metrics": items, **extra}
    if project_hash is not None:
        document["project_hash"] = project_hash
    return write_json(path, document)


# --------------------------------------------------------------------------------------------- engine blocking

#: Runs ``os-optics-kit node ARGS`` (the ``node`` command's ``main``) in a child in which the named top-level packages
#: cannot be imported (as tests/test_cli.py does for every command): any attempt raises ModuleNotFoundError; importing
#: one anyway fails the child.
BLOCKED_RUN = """import sys
blocked = sys.argv[1].split(",")
class Block:
    def find_spec(self, fullname, *args):
        if any(fullname == name or fullname.startswith(name + ".") for name in blocked):
            raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
sys.meta_path.insert(0, Block())
from os_optics_kit.node_tool import main
code = main(sys.argv[2:])
leaked = [name for name in sys.modules if name.split(".")[0] in blocked]
if leaked:
    raise SystemExit(f"imported {leaked}")
raise SystemExit(code)
"""


def run_blocked(blocked, *args, cwd=None):
    """``BLOCKED_RUN`` of ``node ARGS`` (a leading ``"node"`` in ``args`` is the command name)."""
    args = args[1:] if args and args[0] == "node" else args
    return subprocess.run([sys.executable, "-c", BLOCKED_RUN, ",".join(blocked), *[str(a) for a in args]],
                          capture_output=True, text=True, timeout=120, cwd=str(cwd or ROOT), env=child_env(),
                          stdin=subprocess.DEVNULL)


# --------------------------------------------------------------------------------------------- JSON Schema subset

SCHEMA_SNAPSHOTS = ROOT / "docs" / "design-tree" / "schemas"
SCHEMA_NAMES = ("tree", "node", "event", "artifact")


class SchemaError(AssertionError):
    pass


_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool)
    or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}

_SUPPORTED = {"$schema", "$id", "$defs", "$ref", "$comment", "title", "description", "examples", "default", "type",
              "required", "properties", "additionalProperties", "items", "enum", "const", "pattern", "minimum",
              "maximum", "minLength", "maxLength", "minItems", "maxItems", "oneOf", "anyOf", "allOf", "not", "if",
              "then", "else", "uniqueItems", "patternProperties", "format", "exclusiveMinimum", "readOnly",
              "deprecated"}


def _equal(a, b) -> bool:
    return canonical_json(a) == canonical_json(b) if not (isinstance(a, bool) ^ isinstance(b, bool)) else False


def schema_errors(instance, schema, *, root=None, where="$") -> list[str]:
    """Errors of ``instance`` against ``schema`` (a draft 2020-12 subset: type, required, properties,
    additionalProperties, patternProperties, items, enum, const, pattern, minimum/maximum, min/max length/items,
    uniqueItems, $ref to ``#/$defs/...``, oneOf/anyOf/allOf/not, if/then/else). An unsupported keyword is an error,
    so the validator never passes a document silently."""
    root = schema if root is None else root
    if schema is True:
        return []
    if schema is False:
        return [f"{where}: false schema"]
    if not isinstance(schema, dict):
        return [f"{where}: schema is not an object"]
    unknown = set(schema) - _SUPPORTED
    if unknown:
        return [f"{where}: unsupported schema keywords {sorted(unknown)}"]
    errors: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return [f"{where}: unsupported $ref {ref}"]
        target = root
        for part in ref[2:].split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        errors += schema_errors(instance, target, root=root, where=where)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](instance) for t in types):
            return errors + [f"{where}: {instance!r:.80} is not of type {types}"]
    if "const" in schema and not _equal(instance, schema["const"]):
        errors.append(f"{where}: {instance!r:.80} != const {schema['const']!r}")
    if "enum" in schema and not any(_equal(instance, v) for v in schema["enum"]):
        errors.append(f"{where}: {instance!r:.80} not in enum {schema['enum']!r}")
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{where}: {instance!r} does not match {schema['pattern']!r}")
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{where}: longer than {schema['maxLength']}")
    if _TYPES["number"](instance):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{where}: {instance} < minimum {schema['minimum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(f"{where}: {instance} <= exclusiveMinimum {schema['exclusiveMinimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{where}: {instance} > maximum {schema['maximum']}")
    if isinstance(instance, dict):
        for name in schema.get("required", ()):
            if name not in instance:
                errors.append(f"{where}: missing required member {name!r}")
        properties = schema.get("properties", {})
        patterns = schema.get("patternProperties", {})
        for name, value in instance.items():
            matched = False
            if name in properties:
                matched = True
                errors += schema_errors(value, properties[name], root=root, where=f"{where}.{name}")
            for pattern, sub in patterns.items():
                if re.search(pattern, name):
                    matched = True
                    errors += schema_errors(value, sub, root=root, where=f"{where}.{name}")
            if not matched and "additionalProperties" in schema:
                errors += schema_errors(value, schema["additionalProperties"], root=root, where=f"{where}.{name}")
    if isinstance(instance, list):
        if "items" in schema:
            for index, item in enumerate(instance):
                errors += schema_errors(item, schema["items"], root=root, where=f"{where}[{index}]")
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{where}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{where}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems") and len({canonical_json(i) for i in instance}) != len(instance):
            errors.append(f"{where}: items not unique")
    for sub in schema.get("allOf", ()):
        errors += schema_errors(instance, sub, root=root, where=where)
    if "anyOf" in schema and not any(not schema_errors(instance, s, root=root, where=where) for s in schema["anyOf"]):
        errors.append(f"{where}: matches none of anyOf")
    if "oneOf" in schema:
        matches = sum(1 for s in schema["oneOf"] if not schema_errors(instance, s, root=root, where=where))
        if matches != 1:
            errors.append(f"{where}: matches {matches} of oneOf (exactly one required)")
    if "not" in schema and not schema_errors(instance, schema["not"], root=root, where=where):
        errors.append(f"{where}: matches a 'not' schema")
    if "if" in schema:
        if not schema_errors(instance, schema["if"], root=root, where=where):
            if "then" in schema:
                errors += schema_errors(instance, schema["then"], root=root, where=where)
        elif "else" in schema:
            errors += schema_errors(instance, schema["else"], root=root, where=where)
    return errors


def assert_conforms(testcase, instance, schema, label=""):
    errors = schema_errors(instance, schema)
    testcase.assertEqual(errors, [], f"{label} does not conform to its schema")


def published_schema(name):
    """The committed snapshot ``docs/design-tree/schemas/<name>.schema.json`` (None while it does not exist)."""
    path = SCHEMA_SNAPSHOTS / f"{name}.schema.json"
    return json.loads(path.read_bytes()) if path.is_file() else None


def deepcopy(value):
    return copy.deepcopy(value)
