"""Command line of the numerical job runner. Every command prints one JSON document.

    python -m os_optics_kit.numerical_jobs init STATE --run-id demo --budget-us 60000000 --cores 2
    python -m os_optics_kit.numerical_jobs run STATE --job focus --kind optics --input project.json -- COMMAND ...
    python -m os_optics_kit.numerical_jobs status STATE

Several clients may use one STATE at the same time. They share its CPU budget and its first stop.
"""

from __future__ import annotations

from collections.abc import Callable
import contextlib
import io
import json
import signal
import sys
import time
from typing import Any

from .. import _output
from .. import workflow_common as wc
from . import boundary as bounds
from .meter import Meter
from .model import KINDS, STOP_REASONS, JobRequest, Limits, inputs_sha256, refuse
from .receipts import event
from .runner import Runner

EXIT_CODES = {"COMPLETED": 0, "succeeded": 0, "failed": 1, "transient": 2, "cancelled": 3, "running": 3, "ERROR": 4}


def _parser() -> wc.ArgumentParser:
    # As the dispatcher or as a module: the usage shows the command that was typed.
    started = sys.argv[0] if sys.argv and sys.argv[0].startswith("os-optics-kit ") else "python -m os_optics_kit.numerical_jobs"
    parser = wc.ArgumentParser(prog=started, description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, summary: str, *, state: bool = True) -> Any:
        sub = commands.add_parser(name, help=summary, description=summary)
        if state:
            sub.add_argument("state", metavar="STATE", help="the directory of the run")
        return sub

    probe = add("probe", "Test which boundaries this process can prove. Charges no run.", state=False)
    probe.add_argument("--cgroup", metavar="DIR", help="a writable cgroup-v2 directory")
    init = add("init", "Create a run with fixed limits. Repeating it with the same limits changes nothing.")
    init.add_argument("--manifest", metavar="FILE", help="an os-optics.run.v1 manifest from the host")
    init.add_argument("--run-id")
    init.add_argument("--budget-us", type=int, help="cumulative user plus system CPU time")
    init.add_argument("--wall-limit-us", type=int, help="elapsed time since the run began")
    init.add_argument("--cores", type=int, help="cores the running jobs may reserve together (default 1)")
    init.add_argument("--origin-ns", type=int, help="the host's time.monotonic_ns() at time zero of the run")
    init.add_argument("--accept", action="append", default=[], choices=bounds.MODES,
                      help="also attest measurements of this boundary as verified (strict always is)")
    run = add("run", "Run one command and wait for its reconciled receipt.")
    run.add_argument("--request", metavar="FILE", help="an os-optics.numerical-job.v1 request (- reads stdin)")
    run.add_argument("--job")
    run.add_argument("--kind", choices=KINDS)
    run.add_argument("--attempt", type=int, help="2 retries a transient failure once (default 1)")
    run.add_argument("--input", action="append", metavar="FILE", help="an input file to hash (repeatable)")
    run.add_argument("--input-sha256")
    run.add_argument("--remaining-us", type=int, help="CPU limit of this job")
    run.add_argument("--deadline-us", type=int, help="run-relative time by which this job must end")
    run.add_argument("--cores", type=int, default=1, help="cores to reserve (default 1)")
    run.add_argument("--result", default="stdout", metavar="NAME",
                     help="the file the command writes in $OS_OPTICS_JOB_DIR (default: its standard output)")
    run.add_argument("--result-exits", metavar="N,N", type=_codes, default=(),
                     help="exit codes besides 0 with which the command still leaves its result, such as a verdict")
    run.add_argument("--cwd", metavar="DIR", help="working directory (default: the job's own empty directory)")
    run.add_argument("--boundary", choices=("auto", *bounds.MODES), default="auto")
    run.add_argument("--cgroup", metavar="DIR", help="a writable cgroup-v2 directory for the job's leaf")
    run.add_argument("--grace-s", type=float, default=2.0, help="time between asking a job to end and killing it")
    run.add_argument("--wait-s", type=float, default=0.0, help="how long to wait for free cores (default 0)")
    run.add_argument("argv", nargs="+", metavar="COMMAND", help="the command and its arguments, after --")
    cancel = add("cancel", "Ask the owner of a job to end it.")
    cancel.add_argument("--job", required=True)
    stop = add("stop", "End the run by host decision.")
    stop.add_argument("--reason", required=True, choices=[r for r in STOP_REASONS if r != "hard_boundary"])
    add("recover", "Reconcile jobs whose runner died.")
    settle = add("settle", "Attest the CPU time of a finished execution that is incomplete or not accepted.")
    settle.add_argument("--execution", required=True)
    settle.add_argument("--user-us", type=int, required=True)
    settle.add_argument("--system-us", type=int, required=True)
    add("status", "Show spend, limits, first stop and executions.")
    receipts = add("receipts", "Print cumulative receipts in commit order.")
    receipts.add_argument("--after", type=int, default=0, metavar="SEQ", help="the last receipt already taken")
    receipts.add_argument("--actor", help="print observation events recorded by this host instance")
    receipts.add_argument("--ndjson", action="store_true", help="print one receipt or event per line and nothing else")
    return parser


def _codes(value: str) -> tuple[int, ...]:
    return tuple(int(code) for code in value.split(","))


def _document(path: str) -> Any:
    return json.loads(sys.stdin.buffer.read()) if path == "-" else wc.read_json(path)


def _init(args: Any) -> dict:
    if args.manifest:
        if any(v is not None for v in (args.run_id, args.budget_us, args.wall_limit_us, args.cores)):
            raise refuse("BAD_ARGUMENT", "the manifest already states the run ID and limits")
        run_id, limits = Limits.from_manifest(_document(args.manifest))
    else:
        if args.run_id is None or args.budget_us is None:
            raise refuse("BAD_ARGUMENT", "give --manifest, or --run-id and --budget-us")
        run_id, limits = args.run_id, Limits(args.budget_us, args.wall_limit_us, 1 if args.cores is None else args.cores)
    return Meter.create(args.state, run_id, limits, accept=args.accept, origin_ns=args.origin_ns).status()


def _request(args: Any, run_id: str) -> JobRequest:
    argv = args.argv[1:] if args.argv[0] == "--" else args.argv
    local = {"cores": args.cores, "result": args.result, "cwd": args.cwd, "inputs": args.input or (),
             "result_exits": args.result_exits}
    named = {"job": args.job, "kind": args.kind, "attempt": args.attempt, "input_sha256": args.input_sha256,
             "remaining_us": args.remaining_us, "deadline_us": args.deadline_us}
    hashed = inputs_sha256(args.input) if args.input else None
    if args.request:
        if any(v is not None for v in named.values()):
            raise refuse("BAD_ARGUMENT", "the request already states the job")
        request = JobRequest.from_document(_document(args.request), argv, **local)
    else:
        given = {k: v for k, v in named.items() if v is not None}
        if hashed:
            given.setdefault("input_sha256", hashed)
        missing = [k for k in ("job", "kind", "input_sha256") if k not in given]
        if missing:
            raise refuse("BAD_ARGUMENT", "give --request, or --job, --kind and --input", missing=missing)
        request = JobRequest(run_id=run_id, argv=argv, **given, **local)
    if hashed and hashed != request.input_sha256:
        raise refuse("INPUT_CHANGED", "the input files do not match the digest of the request")
    return request


def _submitted(runner: Runner, request: JobRequest, wait_s: float, interrupted: list[int]) -> dict:
    """Submit at once, and again while the cores are taken, until the wait ends. Nothing starts after that or after a
    signal."""
    due = time.monotonic() + wait_s
    busy: wc.WorkflowError | None = None

    def gate() -> None:
        if interrupted:
            raise KeyboardInterrupt
        if busy is not None and time.monotonic() >= due:  # the first submission needs no wait
            raise busy

    while True:
        began = time.monotonic()
        try:
            return runner.submit(request, gate=gate)
        except wc.WorkflowError as exc:
            if exc.code != "CAPACITY_BUSY":
                raise
            busy = exc
        again = time.monotonic() + max(0.1, 5 * (time.monotonic() - began))  # large inputs are hashed again each time
        while not interrupted and (left := min(again, due) - time.monotonic()) > 0:
            time.sleep(min(0.1, left))
        gate()


def _run(args: Any) -> dict:
    request = _request(args, Meter(args.state).identity()[0])
    interrupted: list[int] = []
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda received, _: interrupted.append(received))
    with Runner(args.state, boundary=args.boundary, cgroup=args.cgroup, grace_s=args.grace_s) as runner:
        row = _submitted(runner, request, args.wait_s, interrupted)
        while row["status"] == "running":
            if interrupted:
                if not runner.owns(row["execution"]):  # another client's job goes on
                    raise KeyboardInterrupt
                runner.cancel(execution=row["execution"])
            row = runner.wait(row["execution"], 0.2)
        result = str(runner.result(row["execution"])) if row["result_sha256"] else None
        status = runner.status()
        return {**row, "result": result, "run": {k: status[k] for k in (
            "run_id", "state", "first_stop", "spent_us", "remaining_us", "overrun_us", "spend", "wall_us")}}


def _recover(args: Any) -> dict:
    with Runner(args.state, boundary="local") as runner:
        return {**runner.status(), "status": "COMPLETED"}


def main(argv: list[str] | None = None) -> int:
    lines: list[str] | None = None

    def workflow() -> dict:
        nonlocal lines
        args = _parser().parse_args(argv)
        actions: dict[str, Callable[[], dict]] = {
            "probe": lambda: bounds.capabilities(args.cgroup),
            "init": lambda: _init(args),
            "run": lambda: _run(args),
            "recover": lambda: _recover(args),
            "cancel": lambda: _asked(Meter(args.state).request_cancel(args.job)),
            "stop": lambda: {"first_stop": Meter(args.state).stop(args.reason)},
            "settle": lambda: _asked(Meter(args.state).settle(args.execution, args.user_us, args.system_us)),
            "status": lambda: Meter(args.state).status(),
            "receipts": lambda: _receipts(args),
        }
        document = {"status": "COMPLETED", **actions[args.command]()}
        if args.command == "receipts" and args.ndjson:
            lines = [wc.canonical_json(row) + "\n" for row in document["receipts"]]
        return document

    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = wc.emit(workflow, EXIT_CODES)
    sys.stdout.write(_output.readable(printed.getvalue(), sys.stdout) if lines is None else "".join(lines))
    return code


def _asked(row: dict) -> dict:
    return {"execution": row["execution"], "job": row["job"], "execution_status": row["status"],
            "awaiting": row["awaiting"]}


def _receipts(args: Any) -> dict:
    rows: list[dict] = Meter(args.state).receipts()
    documents, latest = [], dict[str, str]()
    for row in rows:
        document = row
        if args.actor:
            execution = row["args"]["execution"]
            document = event(row, actor=args.actor, causes=[latest[execution]] if execution in latest else [])
            latest[execution] = document["source_id"]
        if row["seq"] > args.after:
            documents.append(document)
    return {"receipts": documents, "last_seq": max(args.after, rows[-1]["seq"] if rows else 0)}
