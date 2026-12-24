"""Small portable JSON stages. CLI and Python use identical evaluators and failure states."""
from __future__ import annotations

from pathlib import Path

from ... import design_scope, workflow_common as wc
from . import acquire, assemblies, comparison, evidence, focus, grids, measurement, prescription, profile


def register(commands):
    group = commands.add_parser("imaging", help="paired assembly and fixed-plane diffraction evidence")
    actions = group.add_subparsers(dest="action", required=True)

    def action(name, *inputs):
        parser = actions.add_parser(name)
        for key in inputs:
            parser.add_argument(key, type=Path)
        parser.add_argument("--out", required=True, type=Path, help="new JSON file")
        return parser

    load = action("import", "project")
    load.add_argument("--profiles", type=Path, required=True, help="one profile, or a file with tasks")
    load.add_argument("--task", help="task name in a file with tasks")
    load.add_argument("--catalog-version", help="compare the glass data with this release (needed for .zmx and .seq)")
    batch = action("batch", "design")
    batch.add_argument("--namespace", choices=("development", "validation", "search"), required=True)
    batch.add_argument("--name", required=True)
    batch.add_argument("--seed", type=int, required=True)
    batch.add_argument("--count", type=int)
    seal = action("commit-sealed", "design")
    seal.add_argument("--name", required=True)
    seal.add_argument("--exclude-seed", type=int, action="append", required=True)
    build = action("assemble", "design")
    source = build.add_mutually_exclusive_group()
    source.add_argument("--batch", type=Path)
    source.add_argument("--commitment", type=Path)
    build.add_argument("--digest", help="previously archived commitment SHA-256")
    build.add_argument("--unit", type=int, help="zero-based unit, omit with no batch for nominal")
    build.add_argument("--ordinals", type=Path)
    sample = action("request", "assembly")
    sample.add_argument("--producer", type=Path, required=True)
    sample.add_argument("--shift-mm", type=float, default=0.0)
    sample.add_argument("--samples", type=int, required=True)
    fields = sample.add_mutually_exclusive_group()
    fields.add_argument("--quick", type=float, nargs="+", metavar="RADIUS", help="fast reading, never an acceptance")
    fields.add_argument("--settings", type=Path, help="JSON sampling settings that replace the profile's")
    source = action("producer")
    source.add_argument("--revision", required=True, help="full Git revision the installed Engine was built from")
    source.add_argument("--wheel", type=Path, help="its wheel file, when it was not installed from a local one")
    action("measure", "request")
    action("consume", "request", "receipt")
    for name in ("evaluate", "focus"):
        check = action(name, "assembly")
        check.add_argument("--producer", type=Path, required=True)
        check.add_argument("--receipts", type=Path, required=True, help="directory of REQUEST_HASH.json records")
        check.add_argument("--measure", action="store_true",
                           help="measure and save missing receipts with the installed Engine")
        choice = check.add_mutually_exclusive_group()
        choice.add_argument("--settings", type=Path, help="JSON sampling settings that replace the profile's")
        choice.add_argument("--samples", type=int, nargs="+", metavar="N", help="pupil densities. One is measured as given")
        if name == "evaluate":
            check.add_argument("--shift-mm", type=float, default=0.0)
        else:
            travel = check.add_mutually_exclusive_group()
            travel.add_argument("--n", type=int, help="equal steps per side, omit for the nominal sensor")
            travel.add_argument("--shifts-mm", type=float, nargs="+", metavar="MM", help="any distinct signed sensor moves")
    agree = action("agreement", "before", "after")
    agree.add_argument("--mtf-tolerance", type=float, required=True)
    agree.add_argument("--illumination-tolerance", type=float)
    agree.add_argument("--distortion-tolerance", type=float)
    collect = action("collect", "design", "nominal")
    collect.add_argument("units", nargs="+", type=Path, help="one full focus file per unit of this design")
    compare = action("compare", "design", "development")
    compare.add_argument("--validation", action="append", default=[], type=Path)
    action("qualify", "design", "collected")


def _run(args):
    action = args.action
    if action == "import":
        task = profile.task_profile(args.profiles, args.task)
        return prescription.import_prescription(args.project, task, args.catalog_version)
    if action == "producer":
        return acquire.installed_producer(args.revision, args.wheel)
    if action == "measure":
        return acquire.measure(wc.read_json(args.request))
    if action == "consume":
        return measurement.consume(wc.read_json(args.request), wc.read_json(args.receipt))
    if action == "agreement":
        return comparison.compare(wc.read_json(args.before), wc.read_json(args.after), mtf_tolerance=args.mtf_tolerance,
                                  illumination_tolerance=args.illumination_tolerance,
                                  distortion_tolerance=args.distortion_tolerance)
    if action in ("request", "evaluate", "focus"):
        assembly, src = wc.read_json(args.assembly), wc.read_json(args.producer)
        settings = wc.read_json(args.settings) if args.settings else None
        if action == "request":
            return measurement.request(assembly, args.shift_mm, args.samples, src, quick=args.quick, settings=settings)
        if args.samples:
            settings = {"pupil_samples": args.samples}

        def saved(request):
            return args.receipts / (request["request_hash"] + ".json")

        def measure(requests):
            missing = [request for request in requests if args.measure and not saved(request).exists()]
            for i in range(0, len(missing), acquire.TOGETHER):
                group = missing[i:i + acquire.TOGETHER]
                for request, receipt in zip(group, acquire.measure_positions(group), strict=True):
                    wc.write_json_atomic(saved(request), receipt)
            for request in requests:
                profile.require(saved(request).is_file(), "missing requested receipt", code="RECEIPT_MISSING",
                                request_hash=request["request_hash"])
            return [wc.read_json(saved(request)) for request in requests]

        if action == "focus" and args.n is None and args.shifts_mm is None:
            profile.require(assembly["unit"] is None, "use --n or --shifts-mm for an assembly")
        elif action == "focus":
            return focus.focus(assembly, args.n, src, measure, shifts_mm=args.shifts_mm, settings=settings, together=True)
        shift = args.shift_mm if action == "evaluate" else 0.0
        return measurement.evaluate_together(assembly, [shift], src, measure, settings=settings)[0]

    design = wc.read_json(args.design)
    p = profile.check_profile(design["profile"])
    if action == "batch":
        return assemblies.batch(p, args.namespace, args.name, args.seed, count=args.count)
    if action == "commit-sealed":
        return assemblies.commit_sealed(p, args.name, args.out, args.exclude_seed)
    if action in ("assemble", "qualify"):
        profile.require(prescription.prepare(design["project"], p, design["catalog"]["version"]) == design,
                        "import the edited Project again")
    if action == "assemble":
        table = wc.read_json(args.batch) if args.batch else None
        profile.require(not table or table["namespace"] != "sealed", "use --commitment and --digest")
        if args.commitment:
            table = assemblies.sealed_batch(p, wc.read_json(args.commitment), args.digest)
        else:
            profile.require(args.digest is None, "unexpected commitment digest")
        return assemblies.assemble(design, table, args.unit,
                                   ordinals=wc.read_json(args.ordinals) if args.ordinals else None)
    if action == "collect":
        return evidence.collect(design, wc.read_json(args.nominal), (wc.read_json(path) for path in args.units))
    if action == "qualify":
        data = evidence.read_batch(args.collected)
        profile.require(data["schema"] == grids.SCHEMA and len(data["designs"]) == 1,
                        "qualify one collected prescription")
        item = data["designs"][0]
        profile.require(item["nominal"]["key"] == design["key"] and item["nominal"]["catalog"] == design["catalog"]
                        and item["nominal"]["producer"] == data["producer"]
                        and all(u["n"] == data["n"] and u.get("shifts_mm") == data.get("shifts_mm") for u in item["units"]), "different prescription, producer or grid")
        return focus.qualify(p, item["nominal"], item["units"], data["batch"])
    return grids.calibrate(p, evidence.read_batch(args.development),
                           tuple(evidence.read_batch(v) for v in args.validation))


def dispatch(args):
    design_scope.guard_review()
    if args.action == "commit-sealed" or getattr(args, "commitment", None) is not None:
        design_scope.guard_delivery("sealed_batch", evaluator_only=True)
    wc.refuse_directory(args.out)
    profile.require(not args.out.exists(), "use a new output file", code="OUTPUT_EXISTS")
    try:
        doc = _run(args)
    except wc.WorkflowError as exc:
        if exc.code != "IMAGING_UNSUPPORTED":
            raise
        doc = {"status": "UNSUPPORTED", "error": exc.as_dict()}
    if args.action == "commit-sealed":
        return {"status": "COMPLETED", "out": str(args.out), "commitment_sha256": doc["commitment_sha256"]}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(wc.json_text(doc))
    status = doc.get("outcome", doc.get("joint", "COMPLETED"))
    if doc.get("status") in ("UNSUPPORTED", "OBSTRUCTED", "UNKNOWN", "EXECUTION_ERROR"):
        status = {"UNSUPPORTED": "OUT_OF_MODEL", "OBSTRUCTED": "FAIL", "UNKNOWN": "UNKNOWN",
                  "EXECUTION_ERROR": "ERROR"}[doc["status"]]
    if status == "NOT_ASSESSED":
        status = "COMPLETED"
    if doc.get("state") in ("VALIDATE", "REVIEW"):
        status = "INCOMPLETE"
    producer = doc.get("producer") or doc.get("raw", {}).get("producer") or doc.get("labels", {}).get(
        "imaging", {}).get("producer")
    if args.action == "producer":
        producer = doc
    return {"status": status, "action": args.action, "out": str(args.out), "sha256": wc.sha256_file(args.out),
            **({"producer": producer} if producer else {}),
            "measurement_status": doc.get("status"), **{k: doc[k] for k in (
                "key", "unit", "sample_id", "request_hash", "outcome", "optimum", "joint", "n", "state", "convergence", "settings",
                "sampling_qualification") if k in doc}}
