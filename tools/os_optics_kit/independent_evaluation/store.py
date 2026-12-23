"""The evaluation queue on disk: equal work once, one record per step, and a resume that never counts twice.

    EVALUATION/
      evaluation.json                       the manifest, the queue rows and the unique evaluations (jobs)
      inputs/<sha256>.json                  the native Projects, byte for byte
      jobs/<job>/lock                       held by the process that works on the job
      jobs/<job>/steps/<step>.<n>.json      attempt n of ``nominal`` or ``u0000``...: STARTED, then FINISHED
      jobs/<job>/evidence/<step>.<n>.json   what the reader kept, for replay

A job is one physical prescription under one condition, software, producer and reader. Its id is the digest of exactly
these, so repeated submissions share it and another catalog, batch or compensation never does. The order of work follows
the ids and says nothing about the order of submission. Only the last finished attempt of a step counts. Earlier ones
still cost. No Project is copied or shown to a reader before every one of them was found clear of the study.

Several processes may run one evaluation: each takes jobs no other process holds. The files stay with the evaluator.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
import functools
import inspect
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from .. import design_scope, workflow_common as wc
from .._filelock import open_lock, try_lock, unlock
from ..live.provider import FED_ENV
from ..study.requests import valid_sample_id
from .clearance import check_cleared
from .contract import CODE, HEX64, Reader, ReadingRefused, blank, check_json, check_manifest, check_reading, refuse

EVALUATION = "os-optics-kit.independent-evaluation-queue.v1"
STEP = "os-optics-kit.independent-evaluation-step.v1"
FILE = "evaluation.json"
#: Attempts of one step before a crash or an error is left as it is.
MAX_ATTEMPTS = 3
#: What a design host sets for the sessions it runs: a search or a review, never an evaluator.
SESSION_ENVS = ("DSH_SESSION_ID", "DSH_OSO_ROOT_SESSION_ID", design_scope.DESIGN_ENV, design_scope.WORKSPACE_ENV,
                design_scope.REVIEW_DIR_ENV)
NOTICE = re.compile(r"notice-[0-9a-f]{64}")
_STEP_FILE = re.compile(r"(nominal|u\d{4,})\.(\d+)\.json")


# ------------------------------------------------------------------------------------------------- isolation

def guard(*folders: str | Path) -> None:
    """Refuse a process of a design session, and a folder inside a design workspace."""
    held = [name for name in SESSION_ENVS if os.environ.get(name)]
    if held:
        raise refuse("EVALUATION_DENIED", "run the evaluator outside design and review sessions", environment=held)
    for folder in folders:
        path = Path(folder).resolve()
        for parent in (path, *path.parents):
            mark = parent / ".os-optics"
            if any((mark / name).exists() for name in ("VERSION", "designs", "team", "live", "current.json")):
                raise refuse("SEARCH_WORKSPACE", "an evaluation cannot be kept in a design workspace")


def separate(out: Path, *inputs: Path) -> None:
    """Results never land beside what was submitted, nor the other way round."""
    a = out.resolve()
    for item in inputs:
        b = item.resolve()
        if a == b or a in b.parents or b in a.parents:
            raise refuse("OUTPUT_IS_INPUT", "keep the output outside the submitted folder and the reverse")


@contextlib.contextmanager
def _unwatched() -> Iterator[None]:
    """No Live channel hears of an evaluation (``live.provider``)."""
    before = os.environ.get(FED_ENV)
    os.environ[FED_ENV] = "1"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(FED_ENV, None)
        else:
            os.environ[FED_ENV] = before


# ------------------------------------------------------------------------------------------------- identity

def software() -> dict:
    """What is installed, in the manifest's form. The source digest tells two builds of one version apart."""
    root = Path(__file__).resolve().parents[1]
    files = {p.relative_to(root).as_posix(): wc.sha256_file(p) for p in sorted(root.rglob("*.py"))}
    from .._version import __version__

    try:
        engine = wc.engine_identity()
    except ImportError:
        engine = {"engine_version": None, "engine_build_id": None}
    return {**engine, "kit_version": __version__, "kit_source_sha256": wc.canonical_digest(files)}


def _check_software(manifest: dict, reader: Reader) -> None:
    if dict(reader.producer) != manifest["producer"]:
        raise refuse("PRODUCER_MISMATCH", "the reader is not the producer the manifest names")
    declared = {k: v for k, v in manifest["software"].items() if v is not None}
    if declared:
        actual = software()
        differs = sorted(k for k, v in declared.items() if actual[k] != v)
        if differs:
            raise refuse("SOFTWARE_MISMATCH", "the installed software is not the declared one", fields=differs)


def _source(item: Any) -> dict:
    """Name, source file and stated configuration of a function, a class or an object."""
    direct = inspect.isfunction(item) or inspect.isclass(item)
    kind = item if direct else type(item)
    try:
        path = inspect.getsourcefile(kind)
    except TypeError:
        path = None
    if path is None or not Path(path).is_file():
        raise refuse("READER_UNIDENTIFIED", "a reader or measurement function needs a source file", name=repr(kind))
    stated = None if direct else getattr(item, "configuration", None)
    if not direct and not isinstance(stated, dict):
        raise refuse("READER_UNIDENTIFIED", "a reading object states every setting that can change a reading as JSON in "
                     "'configuration', or {} when it has none", name=kind.__qualname__)
    check_json(stated, "the configuration of a reader")
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return {"name": kind.__qualname__, "source_sha256": wc.sha256_bytes(data),
            "configuration_sha256": None if stated is None else wc.canonical_digest(stated)}


def made_by(reader: Reader) -> dict:
    """The reader and its measurement function, so a resumed run cannot change them unseen."""
    measure = getattr(reader, "measure", None)
    if measure is None:
        return {**_source(reader), "measure": None}
    home = vars(sys.modules.get(getattr(measure, "__module__", None) or "", object))
    plain = (inspect.isclass(measure) or inspect.isfunction(measure) and measure.__closure__ is None
             and home.get(measure.__name__) is measure)
    if not plain and (inspect.isroutine(measure) or isinstance(measure, functools.partial)):
        raise refuse("READER_UNIDENTIFIED", "measure with a module-level function, or an object that states its "
                     "configuration as JSON in 'configuration'")
    return {**_source(reader), "measure": _source(measure)}


class _Meter:
    """CPU of this process and its ended children, and elapsed time, in microseconds."""

    def __init__(self) -> None:
        self.cpu, self.wall = self._cpu(), time.perf_counter_ns()

    @staticmethod
    def _cpu() -> int:
        t = os.times()
        return time.process_time_ns() // 1000 + round((t.children_user + t.children_system) * 1e6)

    def lap(self) -> dict:
        """Since the last lap. The next one starts here, so nothing between two laps is lost."""
        cpu, wall = self._cpu(), time.perf_counter_ns()
        spent = {"cpu_us": max(0, cpu - self.cpu), "wall_us": (wall - self.wall) // 1000}
        self.cpu, self.wall = cpu, wall
        return spent


# ------------------------------------------------------------------------------------------------- creation

def _cleared(root: Path, key: str) -> tuple[bytes, list[str]]:
    folder = root / key
    if not (folder / "project.json").is_file():
        raise refuse("INPUT_MISSING", "a queued prescription has no project.json", key=key)
    notices = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not path.is_file() or path.name != "project.json" and not NOTICE.fullmatch(path.name):
            raise refuse("INPUT_NOT_CLEARED", "a prescription folder holds project.json and notices only", key=key)
        if path.name != "project.json":
            digest = wc.sha256_file(path)
            if path.name != f"notice-{digest}":
                raise refuse("INPUT_NOT_CLEARED", "a notice does not match its name", key=key)
            notices.append(digest)
    return (folder / "project.json").read_bytes(), notices


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    """The last value of a repeated key wins in JSON, so the first would be copied without having been checked."""
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("a key is repeated")
    return dict(pairs)


def _project(data: bytes, key: str) -> dict:
    try:
        document = json.loads(data, object_pairs_hook=_unique)
    except ValueError as exc:
        raise refuse("INPUT_INVALID", "a Project is not JSON, or repeats a key", key=key) from exc
    if not isinstance(document, dict):
        raise refuse("INPUT_INVALID", "a Project is a JSON object", key=key)
    check_json(document, "the Project")
    return document


def _identity(value: Any) -> dict:
    keys = {"prescription", "method", "physical_key", "project_hash", "engine_input_hash", "materials_checked"}
    good = isinstance(value, dict) and value.keys() == keys and type(value["materials_checked"]) is bool
    good = good and isinstance(value["prescription"], str) and HEX64.fullmatch(value["prescription"]) is not None
    good = good and isinstance(value["method"], str) and CODE.fullmatch(value["method"]) is not None
    good = good and all(value[k] is None or isinstance(value[k], str) and HEX64.fullmatch(value[k])
                        for k in ("physical_key", "project_hash", "engine_input_hash"))
    if not good:
        raise refuse("READER_INVALID", "the reader returned no usable identity")
    return value


def _keep(path: Path, data: bytes) -> None:
    """Bytes on the disk before the queue that names them."""
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def job_id(manifest: dict, reader: dict, condition: dict, prescription: str) -> str:
    """Everything that decides a reading. ``min_passes`` judges the finished batch and changes no reading."""
    measured = {k: v for k, v in condition.items() if k != "min_passes"}
    return wc.canonical_digest([EVALUATION, manifest["software"], manifest["producer"], reader, measured,
                                prescription])


def create(manifest: dict | str | Path, inputs: str | Path, out: str | Path, reader: Reader) -> dict:
    """Check the manifest and every queued Project, and write the queue. Nothing is measured here.

    ``inputs`` holds one folder per key (``<key>/project.json`` and ``notice-<sha256>`` files) and nothing else.
    """
    inputs, out = Path(inputs), Path(out)
    guard(inputs, out)
    separate(out, inputs)
    m = check_manifest(manifest if isinstance(manifest, dict) else wc.read_json(manifest))
    _check_software(m, reader)
    if not inputs.is_dir():
        raise refuse("INPUT_MISSING", "the folder of cleared prescriptions does not exist")
    if any(p.is_symlink() or not p.is_dir() or not valid_sample_id(p.name) for p in inputs.iterdir()):
        raise refuse("INPUT_NOT_CLEARED", "the input folder holds one folder per prescription key and nothing else")
    rows = sorted({(r["key"], r["condition"]) for r in m["queue"]})
    queued = {key for key, _ in rows}
    data = {key: _cleared(inputs, key) for key in sorted(queued | {p.name for p in inputs.iterdir()})}
    documents = {key: _project(raw, key) for key, (raw, _) in data.items()}
    for key, document in documents.items():  # all of them before a reader sees one or a folder is written
        check_cleared(document, key)
    method = made_by(reader)
    identities: dict[tuple[str, str], dict] = {}
    entries: list[dict] = []
    jobs: dict[str, dict] = {}
    first: dict[str, str] = {}
    with _unwatched():
        for key, name in rows:
            condition = m["conditions"][name]
            raw, notices = data[key]
            sha = wc.sha256_bytes(raw)
            slot = sha, wc.canonical_digest(condition)  # a reader checks the whole condition
            if slot not in identities:
                meter = _Meter()
                identity = _identity(reader.identify(documents[key], condition))
                identities[slot] = {**identity, "cost": {**meter.lap(), "bytes_read": len(raw)}}
            identity = identities[slot]
            known = m["keys"] == "PHYSICAL" and identity["physical_key"] is not None
            if known and key != identity["physical_key"]:
                raise refuse("KEY_MISMATCH", "the Project is not the one its key names", key=key)
            job = job_id(m, method, condition, identity["prescription"])
            own = {k: identity[k] for k in ("physical_key", "project_hash", "engine_input_hash", "materials_checked",
                                            "cost")}
            entries.append({"key": key, "condition": name, "job": job, "project_sha256": sha, "notices": notices,
                            "key_check": "VERIFIED" if known else "UNCHECKED", **own})
            jobs.setdefault(job, {"condition": name, "prescription": identity["prescription"],
                                  "method": identity["method"]})
            first[identity["prescription"]] = min(sha, first.get(identity["prescription"], sha))
    for row in jobs.values():  # one Project speaks for the design under every condition, whatever the order
        row["project_sha256"] = first[row["prescription"]]
    folder = wc.prepare_output(out, False)
    (folder / "inputs").mkdir()
    for key in sorted(queued):
        _keep(folder / "inputs" / f"{wc.sha256_bytes(data[key][0])}.json", data[key][0])
    wc.sync_directory(folder / "inputs")
    imports = {k: sum(i["cost"][k] for i in identities.values()) for k in ("cpu_us", "wall_us", "bytes_read")}
    body = {"schema": EVALUATION, "manifest": m, "reader": method, "entries": entries,
            "jobs": dict(sorted(jobs.items())), "import_cost": imports}
    wc.write_json_atomic(folder / FILE, {**body, "sha256": wc.canonical_digest(body)}, durable=True)
    return status(folder)


# ------------------------------------------------------------------------------------------------- reading back

def load(folder: str | Path) -> dict:
    path = Path(folder) / FILE
    if not path.is_file():
        raise refuse("EVALUATION_MISSING", f"{Path(folder).as_posix()} holds no evaluation")
    document = wc.read_json(path)
    body = {k: v for k, v in document.items() if k != "sha256"}
    if document.get("schema") != EVALUATION or document.get("sha256") != wc.canonical_digest(body):
        raise refuse("EVALUATION_CHANGED", "the evaluation is of another version or was edited")
    check_manifest(document["manifest"])
    return document


def steps_of(condition: dict) -> list[str]:
    count = condition["batch"]["count"] if condition["batch"] else 0
    return ["nominal", *(f"u{i:04d}" for i in range(count))]


def attempts(folder: Path, job: str) -> dict[str, list[dict]]:
    """Every attempt of a job by step, oldest first, each checked against its own digest."""
    found: dict[str, dict[int, dict]] = {}
    directory = folder / "jobs" / job / "steps"
    for path in sorted(directory.iterdir()) if directory.is_dir() else ():
        match = _STEP_FILE.fullmatch(path.name)
        if match is None:
            continue
        step, n = match[1], int(match[2])
        try:
            record = wc.read_json(path)
            body = {k: v for k, v in record.items() if k != "sha256"}
        except (ValueError, AttributeError) as exc:
            raise refuse("RECORD_CHANGED", "a step record is not readable", job=job, step=step) from exc
        if (record.get("sha256") != wc.canonical_digest(body) or record.get("schema") != STEP
                or (record["job"], record["step"], record["attempt"]) != (job, step, n)):
            raise refuse("RECORD_CHANGED", "a step record was edited or moved", job=job, step=step)
        found.setdefault(step, {})[n] = record
    for step, rows in found.items():
        if sorted(rows) != list(range(1, len(rows) + 1)):
            raise refuse("RECORD_CHANGED", "an attempt record is missing", job=job, step=step)
    serials = sorted(record["serial"] for rows in found.values() for record in rows.values())
    if serials != list(range(1, len(serials) + 1)):  # numbered through the job: only a loss at the end leaves no gap
        raise refuse("RECORD_CHANGED", "a step record is missing", job=job)
    return {step: [rows[n] for n in sorted(rows)] for step, rows in found.items()}


def current(history: dict[str, list[dict]]) -> dict[str, dict]:
    """The last finished attempt of each step. A repetition that was cut off leaves the reading before it in force."""
    done = {step: [r for r in rows if r["state"] == "FINISHED"] for step, rows in history.items()}
    return {step: rows[-1] for step, rows in done.items() if rows}


def pending(condition: dict, history: dict[str, list[dict]], *, retry_errors: bool = False) -> list[str]:
    """Steps still to do. A confirmed nominal failure ends the job, and so does an unsupported nominal."""
    done = current(history)

    def open_step(step: str) -> bool:
        if step not in done:
            return True
        return (retry_errors and done[step]["reading"]["status"] == "EXECUTION_ERROR"
                and len(history[step]) < MAX_ATTEMPTS)

    units = [step for step in steps_of(condition)[1:] if open_step(step)]
    if open_step("nominal"):
        return ["nominal", *units]
    nominal = done["nominal"]["reading"]
    return [] if nominal["outcome"] == "FAIL" or nominal["status"] == "UNSUPPORTED" else units


# ------------------------------------------------------------------------------------------------- running

def _name(exc: BaseException) -> str:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", type(exc).__name__).upper()
    return re.sub(r"[^A-Z0-9_]", "", words).lstrip("_0123456789")[:64] or "UNNAMED"


def record_path(folder: Path, job: str, step: str, attempt: int) -> Path:
    return folder / "jobs" / job / "steps" / f"{step}.{attempt}.json"


def _write(folder: Path, job: str, step: str, attempt: int, serial: int, state: str, *, durable: bool,
           **facts: Any) -> dict:
    body = {"schema": STEP, "job": job, "step": step, "attempt": attempt, "serial": serial, "state": state, **facts}
    record = {**body, "sha256": wc.canonical_digest(body)}
    wc.write_json_atomic(record_path(folder, job, step, attempt), record, durable=durable)
    return record


def _error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and CODE.fullmatch(code):
        return code
    return _name(exc)


def _same_conditions(reader: Reader, project: dict, condition: dict, evaluation: dict, job: str) -> None:
    """Ask the reader again before it measures. A catalog that is gone or was replaced since then changes the lens."""
    item = evaluation["jobs"][job]
    checked = any(e["materials_checked"] for e in evaluation["entries"]
                  if e["job"] == job and e["project_sha256"] == item["project_sha256"])
    now = _identity(reader.identify(project, condition))
    if ((now["prescription"], now["method"]) != (item["prescription"], item["method"])
            or checked and not now["materials_checked"]):
        raise refuse("IDENTITY_CHANGED", "the design or its materials are no longer what this evaluation was created "
                     "with", job=job)


def _measure(reader: Reader, project: dict, condition: dict, step: str) -> tuple[dict, str | None, str | None]:
    """One checked reading, its evidence as text and its detail.

    A failure of the reader is evidence about the calculation, never about the lens.
    """
    unit = step != "nominal"
    try:
        raw = reader.unit(project, condition, int(step[1:])) if unit else reader.nominal(project, condition)
        reading = check_reading(raw, condition, unit=unit)
        text = None if raw["evidence"] is None else wc.json_text(raw["evidence"])
        return reading, text, raw["detail"]
    except ReadingRefused as exc:
        reasons, detail = ["READING_INVALID"], str(exc)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - recorded as an unknown reading with its cause
        reasons, detail = ["EXECUTION_ERROR", _error_code(exc)], f"{type(exc).__name__}: {exc}"
    raw = blank("EXECUTION_ERROR", reasons, condition, unit=unit)
    return check_reading(raw, condition, unit=unit), None, detail


def _repeated(reading: dict, step: str, done: dict[str, dict]) -> str | None:
    """One draw cannot count twice, and neither can one assembly that decides two units."""
    for name, record in done.items():
        other = record["reading"]
        if step == "nominal" or name in (step, "nominal"):
            continue
        if reading["sample"] is not None and reading["sample"] == other["sample"]:
            return "SAMPLE_REPEATED"
        if "UNKNOWN" not in (reading["outcome"], other["outcome"]) and reading["assembly"] == other["assembly"]:
            return "ASSEMBLY_REPEATED"
    return None


def _step(folder: Path, job: str, step: str, history: dict[str, list[dict]], reader: Reader, project: dict,
          condition: dict, keep_evidence: bool, durable: bool, whole: _Meter) -> dict:
    """``whole`` runs from step to step. Only the last record of a job is written after its last lap."""
    serial = 1 + sum(len(rows) for rows in history.values())
    rows = history.setdefault(step, [])
    attempt = rows[-1]["attempt"] + 1 if rows else 1
    if len(rows) >= MAX_ATTEMPTS:  # every attempt so far ended with its process; this record is no attempt
        reading = check_reading(blank("EXECUTION_ERROR", ["INTERRUPTED_REPEATEDLY"], condition, unit=step != "nominal"),
                                condition, unit=step != "nominal")
        record = _write(folder, job, step, attempt, serial, "FINISHED", durable=durable, reading=reading,
                        detail=None, evidence=None, cost=None)
        rows.append(record)
        return record
    rows.append(_write(folder, job, step, attempt, serial, "STARTED", durable=durable))
    before = record_path(folder, job, step, attempt).stat().st_size
    meter = _Meter()
    reading, text, detail = _measure(reader, project, condition, step)
    measured = meter.lap()
    repeated = _repeated(reading, step, current(history))
    if repeated:
        reading = check_reading(blank("EXECUTION_ERROR", [repeated], condition, unit=True), condition, unit=True)
    kept = None
    if text is not None:
        kept = {"sha256": wc.sha256_bytes(text.encode("ascii")), "bytes": len(text), "kept": keep_evidence}
        if keep_evidence:
            wc.write_text_atomic(folder / "jobs" / job / "evidence" / f"{step}.{attempt}.json", text, durable=durable)
            before += kept["bytes"]
    rows[-1] = _write(folder, job, step, attempt, serial, "FINISHED", durable=durable, reading=reading,
                      detail=detail, evidence=kept,
                      cost={**whole.lap(), "reader": measured, "bytes_before_record": before})
    return rows[-1]


def run(folder: str | Path, reader: Reader, *, max_steps: int | None = None, time_limit_s: float | None = None,
        retry_errors: bool = False, keep_evidence: bool = True, durable: bool = True,
        clock: Callable[[], float] = time.monotonic) -> dict:
    """Work on the queue in this process until it is done or a limit is reached. Finished steps are never repeated.

    ``retry_errors`` measures steps again that ended in ``EXECUTION_ERROR``, under the same conditions and at most
    ``MAX_ATTEMPTS`` times. An unknown or unsupported reading is an answer and is kept. ``durable``: flush every
    record to the disk, so a power failure cannot lose it. A rehearsal with instant readings can do without.
    The reader identifies each design again before its pending steps. A catalog that is missing or changed since
    ``create`` stops the run and records nothing.
    """
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    _check_software(evaluation["manifest"], reader)
    if made_by(reader) != evaluation["reader"]:
        raise refuse("READER_MISMATCH", "continue with the reader and measurement function the evaluation was created "
                     "with", expected=evaluation["reader"], actual=made_by(reader))
    for name, limit in (("max_steps", max_steps), ("time_limit_s", time_limit_s)):
        if limit is not None and not limit > 0:
            raise refuse("BAD_ARGUMENT", f"{name} must be positive")
    end = None if time_limit_s is None else clock() + time_limit_s
    done = busy = 0

    def stop() -> bool:
        return max_steps is not None and done >= max_steps or end is not None and clock() >= end

    with _unwatched():
        for job, item in evaluation["jobs"].items():
            if stop():
                break
            condition = evaluation["manifest"]["conditions"][item["condition"]]
            directory = folder / "jobs" / job
            directory.mkdir(parents=True, exist_ok=True)
            fd = open_lock(directory / "lock")
            try:
                try:
                    try_lock(fd)
                except (BlockingIOError, PermissionError):
                    busy += 1
                    continue
                try:
                    whole = _Meter()
                    history = attempts(folder, job)
                    todo = pending(condition, history, retry_errors=retry_errors)
                    if not todo:
                        continue
                    project = _input(folder, item["project_sha256"])
                    _same_conditions(reader, project, condition, evaluation, job)
                    while todo and not stop():
                        step = todo[0]
                        _step(folder, job, step, history, reader, project, condition, keep_evidence, durable, whole)
                        done += 1
                        # The nominal reading can end the job. A step tried in this run is not tried twice.
                        todo = pending(condition, history, retry_errors=retry_errors) if step == "nominal" else todo[1:]
                        todo = [name for name in todo if name != step]
                finally:
                    unlock(fd)
            finally:
                os.close(fd)
    return {**status(folder), "steps_done": done, "jobs_held_elsewhere": busy}


def _input(folder: Path, sha: str) -> dict:
    data = (folder / "inputs" / f"{sha}.json").read_bytes()
    if wc.sha256_bytes(data) != sha:
        raise refuse("INPUT_CHANGED", "a queued Project was edited", project_sha256=sha)
    return _project(data, sha)


def status(folder: str | Path) -> dict:
    """Progress without any reading."""
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    conditions = evaluation["manifest"]["conditions"]
    planned = finished = open_jobs = 0
    for job, item in evaluation["jobs"].items():
        condition = conditions[item["condition"]]
        history = attempts(folder, job)
        planned += len(steps_of(condition))
        finished += len(current(history))
        open_jobs += bool(pending(condition, history))
    entries, jobs = len(evaluation["entries"]), len(evaluation["jobs"])
    return {"status": "INCOMPLETE" if open_jobs else "COMPLETED", "synthetic":
            evaluation["manifest"]["producer"]["kind"] == "synthetic", "queued": len(evaluation["manifest"]["queue"]),
            "entries": entries, "evaluations": jobs, "shared": entries - jobs, "open": open_jobs,
            "steps": {"planned": planned, "finished": finished}}
