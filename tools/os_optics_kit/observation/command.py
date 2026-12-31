"""Measure selected aspects of finite emitters and receivers. No requested checks means no trace."""

from __future__ import annotations

import sys
from pathlib import Path

from .. import _output, workflow_common as wc
from .catalog import catalog, example
from .evaluate import evaluate, plan
from .evidence import SCHEMA, ensure_new, write_output


def _parser():
    parser = wc.ArgumentParser(prog="os-optics-kit observe", description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)

    def add(name, help_text, *, file=True, output=False):
        p = subs.add_parser(name, help=help_text, description=help_text)
        if file:
            p.add_argument("input", type=Path, help="input JSON document")
        p.add_argument("--out", type=Path, required=output, help="output file (otherwise stdout)")
        p.add_argument("--overwrite", action="store_true", help="allow replacing an existing output file")
        return p

    add("catalog", "list the independent operations, evidence, cost and limits", file=False)
    add("estimate", "estimate array size without allocating members or tracing light")
    add("source", "convert a uniform Lambertian surface and declared spectral response to emitted W")
    ex = add("example", "write an editable example request, without running it", file=False)
    ex.add_argument("name", choices=catalog()["examples"], nargs="?", default="layers")
    build = add("build", "make a native Project from an array specification or request", output=True)
    build.add_argument("--map", type=Path, help="also save frames, members and group IDs separately")
    for action, usage in (
        ("plan", "show likely work and dependencies without tracing"),
        ("run", "evaluate an observation request or select --checks on a Project, evidence file or run directory"),
    ):
        cmd = add(action, usage)
        cmd.add_argument("--plane", help="default receiver ID for checks without an explicit plane")
        cmd.add_argument("--checks", nargs="+", choices=sorted(catalog()["operations"]),
                         help="replace the checks list with named measurements")
        cmd.add_argument("--read-only", action="store_true", help="never start a new trace, even on a cache miss")
        cmd.add_argument("--cache-dir", type=Path, help="reuse compatible observations by physical content")
        if action == "run":
            cmd.add_argument("--save", type=Path, help="save selected evidence for reanalysis, no full export")
    search = add("search", "compare saved rows or search candidates from an editable plan")
    search.add_argument("--directory", type=Path, help="keep per-candidate records and resume data")
    search.add_argument("--cache-dir", type=Path, help="reuse trace evidence, separate from the search directory")
    search.add_argument("--workers", type=int, default=1)
    search.add_argument("--resume", action="store_true")
    add("repeats", "summarize supplied view measurements across randomized repeats")
    png = add("png", "render one layer of a saved chart report with maps enabled", output=True)
    png.add_argument("--check", default="chart")
    png.add_argument("--layer", default="composite")
    png.add_argument("--peak-W", type=float, dest="peak")
    return parser


def _document(path):
    if path.is_dir():
        return {"run": str(path.resolve())}
    obj = wc.read_json(path)
    if not isinstance(obj, dict):
        raise ValueError("input must be a JSON object")
    if obj.get("schema") == SCHEMA:
        return {"artifact": obj}
    if obj.get("schema") == "opensci.project":
        return {"project": str(path.resolve())}
    if obj.get("kind") in ("layers", "channels"):
        return {"array": obj}
    for source in (obj, obj.get("request")):
        if isinstance(source, dict):
            for key in ("run", "artifact", "project"):
                if isinstance(source.get(key), str):
                    source[key] = str((path.resolve().parent / source[key]).resolve())
    return obj


def _guard_paths(args, document):
    """An input file and a saved run are never destinations for generated evidence."""
    path = getattr(args, "input", None)
    protected = {path.resolve()} if path is not None else set()
    for source in (document, document.get("request")):
        if isinstance(source, dict):
            for key in ("project", "artifact", "run"):
                if isinstance(source.get(key), str):
                    protected.add(Path(source[key]).resolve())
    for name in ("cache_dir", "directory", "save", "map", "out"):
        target = getattr(args, name, None)
        if target is not None:
            target = target.resolve()
            if any(p == target or (p.is_dir() and p in target.parents) for p in protected):
                raise ValueError(f"--{name.replace('_', '-')} conflicts with an input or another output")
            if name not in ("cache_dir", "directory") and not args.overwrite:
                ensure_new(target)
            protected.add(target)


def _run(args):
    action = args.action
    obj = _document(args.input) if hasattr(args, "input") else {}
    _guard_paths(args, obj)
    if action == "catalog":
        return catalog()
    if action == "example":
        return example(args.name)
    if action == "source":
        from .radiometry import lambertian_source

        return lambertian_source(**obj)
    if action == "estimate":
        from .arrays import array_estimate

        return array_estimate(obj["array"])
    if action == "build":
        from .arrays import build_array

        model = build_array(obj["array"])
        if args.map:
            content = wc.json_text({k: v for k, v in model.items() if k != "project"})
            write_output(args.map, content.encode(), overwrite=args.overwrite)
        return model["project"]
    if action == "search":
        from .search import search

        return search(obj, directory=args.directory, workers=args.workers, resume=args.resume, cache_dir=args.cache_dir)
    if action == "repeats":
        from .views import compare_repeats

        return compare_repeats(**obj)
    if action == "png":
        from .charts import chart_png

        result = obj["checks"][args.check]["result"] if "checks" in obj else obj
        content = chart_png(result, args.layer, peak_W=args.peak)
        write_output(args.out, content, overwrite=args.overwrite)
        return {"layer": args.layer, "bytes": len(content), "path": str(args.out)}
    if args.checks:
        obj["checks"] = args.checks
    if args.plane is not None:
        obj["plane"] = args.plane
    if args.read_only:
        obj["mode"] = "read_only"
    if action == "plan":
        return plan(obj, cache_dir=args.cache_dir)
    return evaluate(obj, cache_dir=args.cache_dir, save=args.save, overwrite=args.overwrite)


def main(argv=None):
    try:
        with wc.json_cli_stdout():
            args = _parser().parse_args(argv)
            data = _run(args)
            code = 2 if args.action == "run" and data["execution"] in ("partial", "incomplete") else 0
            if args.out is not None and args.action != "png":
                write_output(args.out, wc.json_text(data).encode(), overwrite=args.overwrite)
                brief = {key: data[key] for key in ("execution", "source", "cost", "best", "would_trace") if key in data}
                if args.action == "run":
                    brief["checks"] = {k: v.get("reason", v["status"]) for k, v in data["checks"].items()}
                data = {"path": str(args.out), **brief}
        _output.print_json(data, allow_nan=False)
        return code
    except Exception as exc:
        error = exc.as_dict() if isinstance(exc, wc.WorkflowError) else wc.error_document(exc)
        _output.print_json({"error": wc.json_safe(error)}, sys.stderr)
        return wc.ERROR_EXIT
