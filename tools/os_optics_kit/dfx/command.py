"""The ``os-optics-kit dfx`` subcommands: each takes the parsed arguments and returns the one JSON document the command
prints (``dfx_tool.main`` runs them under ``workflow_common.emit``).

``check`` reads the inputs (``inputs.load``), collects the measurements of the selected families (``collect``),
evaluates them against the effective profile (``evaluate.evaluate``) and writes ``dfx.json``, ``dfx.md`` and ``dfx.csv``
(``report.write_report``). A written report exits 0 (status ``REPORTED``) unless ``--fail-on`` trips (``GATED``, exit
1); a refused request exits 4 with ``{"error": ...}`` on stderr.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import evaluate as ev
from . import inputs as inp
from . import metrics
from . import profile as pf
from . import report as rp
from . import table
from .model import FAMILIES, Measurement

# --------------------------------------------------------------------------------------------- selection

def _items(values: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for value in values or []:
        for item in str(value).split(","):
            item = item.strip()
            if item and item not in out:
                out.append(item)
    return out


def parse_families(family: Sequence[str] | None, select: Sequence[str] | None) -> tuple[tuple[str, ...], bool,
                                                                                       list[str]]:
    """``(families, families_default, rule ids)`` of ``--family dfm,dfa|all`` and ``--select family:dfm`` /
    ``--select rule:ID`` (``BAD_ARGUMENT`` for anything else). No family named: all three, ``families_default``."""

    names: list[str] = []
    rules: list[str] = []
    for item in _items(family):
        names.extend(FAMILIES if item.lower() == "all" else [item.upper()])
    for item in _items(select):
        key, _, value = item.partition(":")
        if key.lower() == "family" and value:
            names.extend(FAMILIES if value.lower() == "all" else [value.upper()])
        elif key.lower() == "rule" and value:
            rules.append(value)
        else:
            raise wc.WorkflowError("BAD_ARGUMENT", f"--select {item!r}: give family:dfm|dfa|dft|all or rule:ID")
    unknown = sorted({name for name in names if name not in FAMILIES})
    if unknown:
        raise wc.WorkflowError("FAMILY_UNKNOWN", f"unknown family {', '.join(unknown)}; families: dfm, dfa, dft, all",
                               families=unknown)
    if not names:
        return FAMILIES, True, rules
    return tuple(f for f in FAMILIES if f in names), False, rules


def tool_identity() -> dict[str, Any]:
    from .. import _version

    try:
        engine = version("os-optics")
    except PackageNotFoundError:
        engine = None
    return {"kit_version": _version.__version__, "engine_version": engine}


# --------------------------------------------------------------------------------------------- check

def collect(inputs: inp.Inputs, profile: pf.EffectiveProfile, families: Sequence[str] = FAMILIES) -> list[Measurement]:
    """The measurements of the selected ``families``: DFM geometry (``dfm``), the angles of incidence of a saved run's
    rays (``incidence``), the mounts' openings (``mounting``) and the requested-tolerance screening (``screening``),
    DFA from the Project's optical solids and the plan (``dfa``, ``insertion``), DFT from the profile's test methods
    (``dft``). The requirements and lens spec are combined per part by ``requirements.for_parts``."""

    selection = inputs.selection
    parts, problems = selection.parts, selection.problems
    found: list[Measurement] = []
    part_requirements = shared = None
    if "DFM" in families or "DFT" in families:
        from . import requirements, surface_metrics

        shared = surface_metrics.SharedAnalyses()
        part_requirements = requirements.for_parts(parts, inputs.requirements, inputs.spec)
    if "DFM" in families:
        from . import dfm, incidence, mounting, screening

        found.extend(dfm.measure(parts, problems, part_requirements, shared=shared))
        found.extend(incidence.measure(parts, selection.bodies, inputs.rays))
        found.extend(mounting.measure(parts, selection.bodies, part_requirements, inputs.plan))
        found.extend(screening.measure(parts, part_requirements, problems))
    if "DFA" in families:
        from . import dfa, insertion

        found.extend(dfa.measure(selection, inputs.plan))
        found.extend(insertion.measure(inputs.plan, configuration=selection.project.get("configuration"),
                                       regions=() if inputs.requirements is None else inputs.requirements.access_regions))
    if "DFT" in families:
        from . import dft

        found.extend(dft.measure(parts, problems, part_requirements, profile.entries("methods"), shared=shared))
    catalog = metrics.catalog()
    for measurement in found:
        metric = catalog.get(measurement.metric_id)
        if metric is None:
            raise AssertionError(f"a measurement of the undeclared metric {measurement.metric_id}")
        if metric.family not in families:
            raise AssertionError(f"metric {metric.metric_id} ({metric.family}) measured for families {families}")
    return found


def run_geometry(args: Any) -> dict[str, Any]:
    """The thinnest glass and the closest air gaps of a Project, printed; no files written."""

    from ..cad import lens_source
    from . import clearance

    document, name, digest = lens_source._read_source(args.source)
    limits = args.profile is not None or args.overlay
    if args.process is not None and not limits:
        raise wc.WorkflowError("BAD_ARGUMENT", "--process selects limits of a profile: give --profile or --overlay")
    profile = pf.load(args.profile, args.overlay) if limits else None
    if profile is not None and not clearance.rules(profile):
        raise wc.WorkflowError("BAD_ARGUMENT", f"the profile {profile.profile_id} has no enabled rule on "
                               f"{', '.join(clearance.METRICS)}")
    found = clearance.check(wc.configured(document, args.configuration), profile=profile, process=args.process,
                            catalog=args.catalog)
    return {"status": "REPORTED", "project": {"name": name, "sha256": digest, "configuration": args.configuration},
            "geometry": found}


def run_pose(args: Any) -> dict[str, Any]:
    """One explicit command on a Project. No files written and no historical plan findings substituted."""

    from ..cad import lens_source
    from . import assembly, dfa

    document, _, _ = lens_source._read_source(args.source)
    if args.identity:
        if args.focus_mm is not None or args.profile is not None or args.overlay:
            raise wc.WorkflowError("BAD_ARGUMENT", "--identity takes only the Project")
        digest = dfa.project_hash(document)
        if digest is None:
            raise wc.WorkflowError("PROJECT_INVALID", "the Engine could not read this Project")
        return {"status": "SHOWN", "project_hash": digest,
                "components": [c["instance_id"] for c in document["components"]]}
    if args.focus_mm is None:
        raise wc.WorkflowError("BAD_ARGUMENT", "--assembly needs the actual --focus-mm command")
    try:
        specification = json.loads(args.assembly.read_bytes(), object_pairs_hook=pf._no_duplicates)
    except (OSError, ValueError) as exc:
        raise wc.WorkflowError("ASSEMBLY_INVALID", f"cannot read {args.assembly.name}: {exc}") from None
    profile = pf.load(args.profile, args.overlay) if args.profile is not None or args.overlay else None
    return assembly.check_pose(document, assembly=specification, focus_mm=args.focus_mm, profile=profile)


def geometry_notices(selection: Any) -> list[str]:
    """What the checked geometry leaves out of the lenses: a diffractive structure (every row measures the base
    surface) and the values of ``cad.lens_fields`` that may concern how a part is made."""

    parts = [*selection.parts, *(p.part for p in selection.problems if p.part is not None)]
    found = [f"{part.element_id} {surface.surface_id}: the rows measure the base surface; its diffractive structure (zones, "
             "steps, relief depth) is not checked." for part in parts for surface in part.surfaces if surface.diffractive]
    return found + [f"{part.element_id} {o.where}: {o.field} is not used by any row." for part in parts
                    for o in part.omissions if o.drawn]


def spec_texts(inputs: inp.Inputs) -> list[dict[str, Any]]:
    """The ISO 10110 and roughness texts of the lens spec per element, each with what it states in fixed units (the form
    ``3/`` is in its own row)."""

    from . import requirements

    if inputs.spec is None:
        return []
    found = requirements.for_parts(inputs.selection.parts, inputs.requirements, inputs.spec)
    return [{"element_id": element_id, **declaration.as_dict()} for element_id, stated in found.items()
            for declaration in (*stated.declarations, *(d for s in stated.surfaces.values() for d in s.declarations))]


def run_check(args: Any) -> dict[str, Any]:
    families, families_default, selected_rules = parse_families(args.family, args.select)
    rules = [*_items(args.rule_ids), *selected_rules]
    profile = pf.load(args.profile, [*args.overlay, *args.packs])
    selection = ev.Selection(families=families, rules=tuple(dict.fromkeys(rules)) if rules else None,
                             skip=tuple(_items(args.skip)), process=args.process, families_default=families_default)
    ev.check_selection(profile, selection)
    out = Path(args.out)
    files, dirs = inp.input_paths(args)
    inp.check_output_location(out, dirs)
    wc.check_output(out, args.overwrite, rp.PRODUCED, keep=files)

    loaded = inp.load(args, families=families)
    measurements = collect(loaded, profile, families)
    body = ev.evaluate(measurements, profile, selection)
    body["notices"] = [*body["notices"], *loaded.notices, *geometry_notices(loaded.selection)]
    body["spec_texts"] = spec_texts(loaded) if "DFM" in families else []
    document = rp.build_report(body, loaded.record(), tool_identity())
    out_dir = wc.prepare_output(out, args.overwrite, rp.PRODUCED, keep=files)
    paths = rp.write_report(document, out_dir)
    tripped = ev.gate(document, args.fail_on)
    families_status = {f["family"]: f["status"] for f in document["coverage"]["families"]}
    return {"status": "GATED" if tripped else "REPORTED", "worst_status": document["summary"]["status"],
            "counts": document["summary"]["counts"], "families": families_status,
            "profile": {"id": profile.profile_id, "version": profile.profile_version, "status": profile.status},
            "out": paths, "notices": document["notices"], "gate": {"fail_on": args.fail_on, "tripped": tripped}}


# --------------------------------------------------------------------------------------------- rules / metrics

def _profile(args: Any) -> pf.EffectiveProfile:
    return pf.load(getattr(args, "profile", None), [*(getattr(args, "overlay", None) or [])])


def rule_table(profile: pf.EffectiveProfile, family: str | None = None) -> list[dict[str, Any]]:
    """Every rule of the profile (of one family) with its metric and resolved limit rows."""

    catalog = metrics.catalog()
    sources = profile.by_id("sources")
    out = []
    for rule in sorted(profile.entries("rules"), key=lambda r: (FAMILIES.index(r["family"]), r["rule_id"])):
        if family is not None and rule["family"] != family:
            continue
        metric = catalog[rule["metric"]]
        limits = []
        for limit in profile.limits_of(rule["rule_id"]):
            limits.append({**{k: limit.get(k) for k in ("limit_id", "value", "unit", "policy", "basis", "assumption",
                                                        "note")},
                           "scope": dict(limit.get("scope") or {}), "scope_text": pf.scope_text(limit.get("scope")),
                           "value_in_metric_unit": None if limit.get("value") is None or limit.get("unit") is None
                           else ev.fraction_text(ev.limit_value(limit, metric)),
                           "sources": [sources[ref] for ref in limit.get("source_refs") or [] if ref in sources]})
        out.append({"rule_id": rule["rule_id"], "family": rule["family"], "title": rule.get("title"),
                    "metric": metric.as_dict(), "comparator": rule["comparator"], "enabled": rule.get("enabled", True),
                    "note": rule.get("note"), "limits": limits})
    return out


def rules_list(args: Any) -> dict[str, Any]:
    family = args.family.upper() if args.family else None
    if family is not None and family not in FAMILIES:
        raise wc.WorkflowError("FAMILY_UNKNOWN", f"unknown family {args.family}; families: dfm, dfa, dft")
    profile = _profile(args)
    rows = [{"rule_id": r["rule_id"], "family": r["family"], "metric": r["metric"]["metric_id"],
             "unit": r["metric"]["unit"], "comparator": r["comparator"], "enabled": r["enabled"],
             "limits": len(r["limits"]), "policies": sorted({limit["policy"] for limit in r["limits"]})}
            for r in rule_table(profile, family)]
    return {"status": "LISTED", "profile": {"id": profile.profile_id, "version": profile.profile_version,
                                            "status": profile.status}, "rules": rows, "notices": profile.notices()}


def rules_show(args: Any) -> dict[str, Any]:
    profile = _profile(args)
    rows = [r for r in rule_table(profile) if r["rule_id"] == args.rule_id]
    if not rows:
        raise wc.WorkflowError("RULE_UNKNOWN", f"the profile {profile.profile_id} declares no rule {args.rule_id!r}",
                               rules=[args.rule_id], known=sorted(profile.by_id("rules"))[:200])
    return {"status": "SHOWN", "profile": {"id": profile.profile_id, "version": profile.profile_version,
                                           "status": profile.status}, "rule": rows[0], "notices": profile.notices()}


def metrics_list(args: Any) -> dict[str, Any]:
    catalog = metrics.catalog()
    rows = [m.as_dict() for m in sorted(catalog.values(), key=lambda m: (FAMILIES.index(m.family), m.metric_id))]
    return {"status": "LISTED", "metrics": rows}


# --------------------------------------------------------------------------------------------- profile

def _base_layer(reference: str | None) -> pf.Layer:
    layer = pf.read_layer(reference or pf.DEFAULT_PROFILE)
    problems, _ = pf.validate_layers([layer])
    if problems:
        raise pf.refusal(problems, f"the base profile {layer.name} does not validate")
    return layer


def profile_validate(args: Any) -> dict[str, Any]:
    target = Path(args.target)
    wc.refuse_unreadable(target)  # a closed profile is READ_DENIED, not an unknown one
    if target.is_dir():
        base = _base_layer(args.base)
        document = table.load_validated(target, base.document)
        layer = pf.Layer(document, target.name, wc.canonical_digest(document), "TABLE", target)
    elif target.is_file() or str(args.target) in pf.BUNDLED:
        layer = pf.read_layer(target if target.is_file() else str(args.target))
    else:
        raise wc.WorkflowError("PROFILE_UNKNOWN", f"{target.name} is neither a bundled profile "
                               f"({', '.join(pf.bundled_names())}) nor a profile file or table directory",
                               profile=target.name, bundled=pf.bundled_names())
    document = layer.document
    layers = [layer]
    if isinstance(document, dict) and document.get("kind") == pf.OVERLAY:
        layers.insert(0, _base_layer(args.base))
    problems, profile = pf.validate_layers(layers)
    if profile is None:
        raise pf.refusal(problems, f"{target.name} does not validate")
    return {"status": "VALID", "problems": [], "kind": document.get("kind"), "profile_id": document.get("profile_id"),
            "profile_version": document.get("profile_version"), "effective_digest": profile.effective_digest,
            "layers": list(profile.layers), "warnings": profile.uncertainty_warnings()}


def _md_cell(value: Any) -> str:
    return str("" if value is None else value).replace("|", "\\|").replace("\n", " ")


def rule_table_markdown(profile: pf.EffectiveProfile, rows: Sequence[dict[str, Any]]) -> str:
    lines = [f"# DFX profile {profile.profile_id} {profile.profile_version} ({profile.status})", ""]
    lines += [f"> {_md_cell(notice)}" for notice in profile.notices()]
    lines += ["", "| rule | family | metric | unit | comparator | limit | scope | policy | basis | sources |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for rule in rows:
        cells = [rule["rule_id"], rule["family"], rule["metric"]["metric_id"], rule["metric"]["unit"],
                 rule["comparator"]]
        if not rule["enabled"]:
            lines.append("| " + " | ".join(_md_cell(c) for c in [*cells, "(rule disabled)", "", "", "", ""]) + " |")
        for limit in rule["limits"] or [{}]:
            value = f"{limit.get('value')} {limit.get('unit')}" if limit.get("value") is not None else ""
            refs = ", ".join(s["source_id"] for s in limit.get("sources") or [])
            lines.append("| " + " | ".join(_md_cell(c) for c in [*cells, value, limit.get("scope_text"),
                                                                 limit.get("policy"), limit.get("basis"), refs])
                         + " |")
    lines += ["", "## Metric definitions", ""]
    seen = set()
    for rule in rows:
        metric = rule["metric"]
        if metric["metric_id"] in seen:
            continue
        seen.add(metric["metric_id"])
        lines += [f"- `{metric['metric_id']}` ({metric['unit']}): {metric['definition']}"]
    return "\n".join(lines) + "\n"


def profile_show(args: Any) -> dict[str, Any]:
    profile = _profile(args)
    rows = rule_table(profile)
    if args.format == "md":
        text = rule_table_markdown(profile, rows)
        if args.out is None:
            return {"status": "SHOWN", "format": "md", "text": text}
        out = Path(args.out)
        _check_out_file(out, args.overwrite, args)
        wc.write_text_atomic(out, text)
        return {"status": "WRITTEN", "format": "md", "out": out.as_posix()}
    document = {"profile": profile.as_report(), "notices": profile.notices(), "rules": rows,
                "processes": profile.entries("processes"), "methods": profile.entries("methods"),
                "sources": profile.entries("sources")}
    if args.out is None:
        return {"status": "SHOWN", "format": "json", **document}
    out = Path(args.out)
    _check_out_file(out, args.overwrite, args)
    wc.write_text_atomic(out, rp.render_json(document))
    return {"status": "WRITTEN", "format": "json", "out": out.as_posix()}


def _check_out_file(out: Path, overwrite: bool, args: Any) -> None:
    wc.refuse_directory(out)
    if out.exists() and not overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{out.as_posix()} exists; choose a new file or use --overwrite",
                               out=out.as_posix())
    for item in [getattr(args, "profile", None), getattr(args, "target", None), *(getattr(args, "overlay", None) or [])]:
        if item is None or not Path(item).exists():
            continue
        path = Path(item).resolve()
        if path == out.resolve() or (path.is_dir() and path in out.resolve().parents):
            raise wc.WorkflowError("OUTPUT_IS_INPUT", f"{out.as_posix()} is or lies inside the input {path.name}; "
                                   "inputs are never modified", out=out.as_posix(), input=path.name)


def profile_tolerance(args: Any) -> dict[str, Any]:
    from .tolerance import tolerance_spec

    spec = tolerance_spec(_profile(args), wc.read_json(args.target), wc.read_json(args.mapping))
    out = args.out
    _check_out_file(out, False, args)
    if spec.get("base_project"):
        if not isinstance(spec["base_project"], str):
            raise wc.WorkflowError("SPEC_INVALID", "base_project must be a path")
        base = (args.target.parent / spec["base_project"]).resolve()
        if out.resolve() == base:
            raise wc.WorkflowError("OUTPUT_IS_INPUT", "choose an output separate from the base Project")
        try:
            spec["base_project"] = Path(os.path.relpath(base, out.parent)).as_posix()
        except ValueError:  # different Windows drives
            spec["base_project"] = base.as_posix()
    wc.write_text_atomic(out, wc.canonical_json(spec) + "\n")
    return {"status": "WRITTEN", "out": out.as_posix(), "dfx_assumptions": spec["dfx_assumptions"]}


def profile_export(args: Any) -> dict[str, Any]:
    profile = _profile(args)
    document = profile.document
    if len(profile.layers) > 1:
        # the merged result is one document: carry the notices of every surviving public-screening layer into its
        # statement, so a reader of the exported table still sees them whatever the last layer's status
        own = pf.PUBLIC_NOTICE.format(profile_id=profile.profile_id, profile_version=profile.profile_version)
        warnings = profile.uncertainty_warnings()  # not carried: the exported profile gives them again
        extra = [n for n in profile.notices()[1 if profile.statement else 0:] if n not in warnings
                 and not (profile.status == pf.PUBLIC_SCREENING and n == own) and n not in profile.statement]
        if extra:
            document = {**document, "statement": " ".join([profile.statement, *extra]).strip()}
    files = table.export_tables(document, effective=len(profile.layers) > 1)
    out = Path(args.out)
    inputs = [Path(p) for p in [args.profile, *args.overlay] if p is not None and Path(p).exists()]
    inp.check_output_location(out, [p for p in inputs if p.is_dir()])
    keep = [p for p in inputs if p.is_file()]
    out_dir = wc.prepare_output(out, args.overwrite, table.TABLE_FILES, keep=keep)
    table.write_tables(files, out_dir)
    return {"status": "EXPORTED", "out": out_dir.as_posix(), "files": list(files),
            "profile": {"id": profile.profile_id, "version": profile.profile_version, "status": profile.status},
            "effective_digest": profile.effective_digest}


def profile_text(document: dict) -> str:
    """A profile document as written by ``profile import``: sorted keys, indent 1, UTF-8, trailing newline."""

    return json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def profile_import(args: Any) -> dict[str, Any]:
    directory = Path(args.directory)
    if not directory.is_dir():
        raise wc.WorkflowError("TABLE_INVALID", f"{directory.name} is not a table directory",
                               problems=[{"file": None, "row": None, "column": None, "code": "MISSING_FILE",
                                          "message": f"{directory.name} is not a directory"}])
    out = Path(args.out)
    inp.check_output_location(out, [directory])
    _check_out_file(out, args.overwrite, args)
    base = _base_layer(args.base).document if getattr(args, "base", None) else None
    document = table.load_validated(directory, base)
    wc.write_text_atomic(out, profile_text(document))
    return {"status": "IMPORTED", "out": out.as_posix(), "kind": document.get("kind"),
            "profile_id": document.get("profile_id"), "profile_version": document.get("profile_version"),
            "sha256": wc.sha256_file(out)}
