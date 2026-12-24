"""Build and recover physical lens starting points without ranking them against mature designs.

    os-optics-kit architecture SPEC.json --out DIR [--branch NEW [--parent REF] [--workspace WS]]

Each call handles one origin and a sequence of mutations, with its own first-order
evaluation allowance. The normal optimize, edit, Engine run and design-tree files
are the evidence. No Project target is used to prune a recovering structure.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from . import lens_mutations, optimize, pattern_files, workflow_common as wc


def _invalid(message: str) -> wc.WorkflowError:
    return wc.WorkflowError("SPEC_INVALID", message)


def _number(value: Any, name: str, *, positive: bool = True) -> float:
    if (isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value)
            or (positive and value <= 0)):
        raise _invalid(f"{name} must be a {'positive ' if positive else ''}finite number")
    return float(value)


def _fields(obj: Any, required: set[str], optional: tuple[str, ...] = ()) -> None:
    if not isinstance(obj, dict):
        raise _invalid(f"expected an object with {sorted(required)}")
    if missing := required - obj.keys():
        raise _invalid(f"missing fields {sorted(missing)}")
    if unknown := obj.keys() - required - set(optional):
        raise _invalid(f"unknown fields {sorted(unknown)}")


def power_profile(groups: list[dict], *, wavelength_nm: float, waist_radius_mm: float,
                  image_distance_mm: float) -> dict:
    """One native thick singlet per power group, with optional circular stops.
    Gaps run from the previous exit vertex to the new entrance vertex in mm.
    Use a 1 mW Gaussian probe along +X and a plane behind the last vertex.
    """
    from . import optical_designs as od

    wavelength = _number(wavelength_nm, "wavelength_nm")
    source = od.gaussian_source(wavelength_nm=wavelength, waist_radius_mm=_number(waist_radius_mm, "waist_radius_mm"),
                                position_mm=[-5, 0, 0])
    document = od._project(source)
    document["environment"] = {"pressure_pa": "0"}
    x = 0.0
    if not isinstance(groups, list) or not groups:
        raise _invalid("groups must be a non-empty list")
    for i, item in enumerate(groups):
        if not isinstance(item, dict):
            raise _invalid("each group is a native singlet or a circular stop")
        params = dict(item)
        name = f"G{i + 1}"
        if i:
            x += _number(params.pop("gap_mm", None), f"{name}.gap_mm")
        if set(params) & {"model_id", "display_name", "instance_id", "design_wavelength_nm", "focal_length_mm",
                          "cylinder_axis"}:
            raise _invalid(f"{name} uses generated ids, rotational optics and the common wavelength")
        params.update(model_id=name, display_name=name)
        if "opening_diameter_mm" in params:
            kind = "aperture.circular"
        else:
            kind = "lens.singlet"
            power = _number(params.pop("power_per_mm", None), f"{name}.power_per_mm", positive=False)
            if power == 0:
                raise _invalid(f"{name}.power_per_mm must be non-zero")
            params.update(focal_length_mm=repr(1 / power), design_wavelength_nm=repr(wavelength))
        document = od._add(document, kind, params, name, (x, 0, 0), od.BEAM_ALONG_X)
        if kind == "lens.singlet":
            lens = od.by_id(document["optical_models"], "model_id", name)["model"]
            x += float(lens["surfaces"][-1]["vertex_z_mm"])
    if not any(c["optical_role"] == "lens" for c in document["components"]):
        raise _invalid("at least one powered group is required")
    x += _number(image_distance_mm, "image_distance_mm")
    document["observations"] = [od.observation_plane("image", (x, 0, 0))]
    return document


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _review_evidence(info: dict) -> None:
    """Keep genuine gaps in a caller's report visible, without inferring any permission."""
    source, notice = info.get("provenance"), info["license"]
    if (not isinstance(source, dict) or source.get("type") not in ("self_built", "patent", "paper", "textbook")
            or not _text(source.get("reference")) or ("locator" in source and not _text(source["locator"]))):
        raise _invalid("expected a Lens original source with type, reference and any available locator")
    if notice is not None and not (
            isinstance(notice, dict) and _text(notice.get("attribution")) and _text(notice.get("redistribution"))
            and isinstance(notice.get("notice_paths"), list)
            and all(_text(p) and p != "licenses/attributions.json" for p in notice["notice_paths"])):
        raise _invalid("expected Lens attribution, redistribution terms and a list of notice paths")
    media, missing = info["media"], info["unconfirmed"]
    fields = ("model_id", "from_surface_id", "to_surface_id", "material_id")
    if not isinstance(media, list) or not all(
            isinstance(row, dict) and all(_text(row.get(key)) for key in fields) for row in media):
        raise _invalid("expected the Lens list of model, surface and material IDs")
    if not isinstance(missing, list) or not all(_text(item) for item in missing):
        raise _invalid("expected a list of unconfirmed Lens fields")
    for field, absent in (("provenance.locator", source["type"] != "self_built" and "locator" not in source),
                          ("license", notice is None), ("media", not media)):
        if absent != (field in missing):
            raise _invalid(f"Lens unconfirmed disagrees with {field}")


def _check_media(project: dict, media: list[dict]) -> None:
    """Compare with the original file, before normalization or any proposed substitution."""
    definitions = {row["material_id"]: row for row in project.get("model_materials") or []}
    expected = []
    for entry in project.get("optical_models") or []:
        model = entry["model"]
        if model["model_kind"] != "SURFACE_SEQUENCE":
            continue
        surfaces = model["surfaces"]
        for i, name in enumerate(model.get("media") or []):
            expected.append((entry["model_id"], surfaces[i]["surface_id"], surfaces[i + 1]["surface_id"], name))
    if [(m["model_id"], m["from_surface_id"], m["to_surface_id"], m["material_id"]) for m in media] != expected:
        raise wc.WorkflowError("DONOR_MISMATCH", "Lens media differ from the original Project")
    for gap in media:
        material = definitions.get(gap["material_id"])
        # Older summaries can omit the fingerprint and catalog attribution. Check both when supplied.
        if "material_sha256" in gap:
            digest = None
            if material is not None:
                # Lens hashes compact sorted UTF-8 JSON, including non-ASCII material names.
                raw = json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                digest = wc.sha256_bytes(raw.encode("utf-8"))
            if gap["material_sha256"] != digest:
                raise wc.WorkflowError("DONOR_MISMATCH", "Lens material fingerprint differs from the original Project")
        if "copied_from" in gap or "material_sha256" in gap:
            if gap.get("copied_from") != (material or {}).get("copied_from"):
                raise wc.WorkflowError("DONOR_MISMATCH", "Lens material edition differs from the original Project")


def _review(spec: dict, directory: Path, digest: str | None) -> dict:
    """Check the binding to the caller's source review. Preserve all notices and missing information."""
    if not isinstance(spec.get("reuse_review"), str) or not spec["reuse_review"].strip():
        raise _invalid("state your reuse_review of this Lens source and the terms before use")
    donor = spec.get("lens")
    if isinstance(donor, str):
        try:
            donor = wc.read_json(directory / donor)
        except (OSError, ValueError) as exc:
            raise _invalid(f"cannot read Lens donor response: {exc}") from None
    if not isinstance(donor, dict) or donor.get("ok") is not True or not isinstance(donor.get("result"), dict):
        raise _invalid("lens must be the inspect_donor response or its JSON file")
    info = donor["result"]
    if not (_text(info.get("record_id")) and type(info.get("revision")) is int and info["revision"] > 0
            and _text(info.get("record_hash")) and isinstance(info.get("native_project"), dict)
            and _text(info["native_project"].get("engine_version"))
            and isinstance(donor.get("snapshot"), dict) and _text(donor["snapshot"].get("id"))
            and {"configuration_id", "media", "license", "unconfirmed"} <= info.keys()
            and (info["configuration_id"] is None or _text(info["configuration_id"]))):
        raise _invalid("incomplete Lens donor identity")
    if info.get("material_validation") != "NOT_PERFORMED" or "substitution" in info:
        raise _invalid("expected inspect_donor with material_validation NOT_PERFORMED")
    _review_evidence(info)
    if (not digest or digest != info["native_project"].get("sha256")
            or spec.get("configuration") != info["configuration_id"]):
        raise wc.WorkflowError("DONOR_MISMATCH", "Lens requires the matching original bytes and configuration")
    return donor


def _pattern_dir(spec: dict, directory: Path) -> Path:
    """The folder of the donor Project's modulator pattern files."""
    return (directory / spec["project"]).parent if isinstance(spec.get("project"), str) else directory


def _origin(spec: dict, directory: Path) -> tuple[dict, dict, str, dict, bytes | None]:
    data = None
    common = ("mutations", "materials", "recovery")
    if "groups" in spec:
        _fields(spec, {"groups", "wavelength_nm", "waist_radius_mm", "image_distance_mm"}, common)
        args = {k: v for k, v in spec.items() if k not in common}
        project = wc.build_design(power_profile, args, "groups")
        path = [c["instance_id"] for c in project["components"] if c["instance_id"] != "SRC"]
        source, plane = "SRC", "image"
        origin: dict[str, Any] = {"kind": "power_profile"}
    else:
        _fields(spec, {"project", "wavelength_nm", "components", "source_id", "plane"},
                common + ("configuration", "lens", "reuse_review"))
        if isinstance(spec["project"], str):
            try:
                data = (directory / spec["project"]).read_bytes()
                project = json.loads(data)
            except (OSError, ValueError) as exc:
                raise _invalid(f"cannot read donor Project: {exc}") from None
            digest = wc.sha256_bytes(data.replace(b"\r\n", b"\n"))
        else:
            project, digest = spec["project"], None
        if not isinstance(project, dict):
            raise _invalid("project must be a JSON object or a path to one")
        path, source, plane = spec["components"], spec["source_id"], spec["plane"]
        configuration = spec.get("configuration")
        origin = {"kind": "donor", "file_sha256": digest, "configuration": configuration}
        if "lens" in spec or "reuse_review" in spec:
            origin.update(lens=_review(spec, directory, digest), reuse_review=spec["reuse_review"],
                          lens_source_verification="UNVERIFIED")
    if not isinstance(path, list) or not path or not all(isinstance(s, str) and s for s in [*path, source, plane]):
        raise _invalid("name the components in propagation order, one source_id and the observation plane")
    if len(set(path)) != len(path):
        raise _invalid("the component path must have distinct ids")
    origin.update(optimize._base_identity(project, _pattern_dir(spec, directory)))
    if "lens" in origin:
        _check_media(project, origin["lens"]["result"]["media"])
    if not any(c.get("observation_id") == plane for c in project.get("observations", [])):
        raise _invalid(f"unknown observation plane {plane!r}")
    if not any(c.get("instance_id") == source and c.get("source_model") for c in project.get("components", [])):
        raise _invalid(f"unknown source {source!r}")
    request = {"components": path, "source_id": source,
               "wavelength_nm": _number(spec["wavelength_nm"], "wavelength_nm")}
    return project, request, plane, origin, data


def _configured(project: dict, configuration: str | None) -> dict:
    """A material proposal can fail Engine validation while selecting a configuration."""
    from os_optics.local import LocalRunError

    try:
        return wc.configured(project, configuration, option='"configuration" in the spec', path="configuration")
    except LocalRunError as exc:
        raise wc.WorkflowError("PROJECT_REJECTED", "os-optics refused the Project while selecting its configuration",
                               problems=wc._problems(exc)) from None


def _recovery(spec: Any) -> tuple[dict, list[str]]:
    if spec is None:
        return {}, []
    _fields(spec, {"radii", "max_evaluations"}, ("efl_mm", "bfl_mm"))
    if not {"efl_mm", "bfl_mm"}.intersection(spec):
        raise _invalid("recovery needs an efl_mm or bfl_mm goal")
    for key in ("efl_mm", "bfl_mm"):
        if key in spec:
            _fields(spec[key], {"goal", "tolerance"})
            _number(spec[key]["goal"], key, positive=False)
            _number(spec[key]["tolerance"], key + ".tolerance")
    cap = spec["max_evaluations"]
    if type(cap) is not int or cap <= 0:
        raise _invalid("max_evaluations must be a positive integer")
    if not isinstance(spec["radii"], list) or not spec["radii"]:
        raise _invalid("radii is a non-empty list of bounded radius edits")
    ids = []
    for row in spec["radii"]:
        _fields(row, {"model_id", "surface_id", "bounds_mm"})
        if not all(isinstance(row[k], str) and row[k] for k in ("model_id", "surface_id")):
            raise _invalid("each radius needs a model_id and a surface_id")
        bounds = row["bounds_mm"]
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise _invalid("bounds_mm takes two signed radii")
        low, high = (_number(b, "bounds_mm", positive=False) for b in bounds)
        if not (low < high < 0 or 0 < low < high):
            raise _invalid("radius bounds must increase and must not span zero")
        ids.append(row["model_id"])
    return spec, ids


def _recover(project: dict, request: dict, spec: dict, out: Path, pattern_dir: Path) -> tuple[dict, dict]:
    from .optical_designs import by_id

    variables = []
    for item in spec["radii"]:
        name, face = item["model_id"], item["surface_id"]
        surfaces = by_id(project["optical_models"], "model_id", name)["model"]["surfaces"]
        indices = [i for i, s in enumerate(surfaces) if s["surface_id"] == face and s.get("radius_mm")]
        if len(indices) != 1:
            raise _invalid(f"{name}/{face} must have a finite radius")
        op = {"op": "set_optical_model_value", "model_id": name,
              "path": f"/surfaces/{indices[0]}/radius_mm", "value": "$value"}
        variables.append({"name": f"{name}_{face}", "unit": "mm", "bounds": item["bounds_mm"], "ops": [op]})
    objectives = [{"name": q, "source": {"paraxial": dict(request, quantity=q)},
                   "goal": spec[q]["goal"], "scale": spec[q]["tolerance"]}
                  for q in ("efl_mm", "bfl_mm") if q in spec]
    result = optimize.run({"project": project, "variables": variables, "objectives": objectives,
                           "solver": {"max_evaluations": spec["max_evaluations"]}}, out, spec_dir=pattern_dir)
    if result["status"] == "INTERRUPTED":
        raise KeyboardInterrupt
    if result["best"] is not None:
        project = wc.read_json(out / "best-project.json")
    return project, {k: result[k] for k in ("status", "counts", "termination", "infeasible_reasons", "verification")}


def _measure(project: dict, request: dict) -> dict:
    """Read signed powers and group boundaries from the Engine, independent of names and file counts."""
    from os_optics.local import LocalRunError, paraxial_analysis
    from os_optics.local.paraxial import ParaxialError

    try:
        reply = paraxial_analysis(project, request)
    except (LocalRunError, ParaxialError) as exc:
        return {"error": str(exc)}
    models = {entry["model_id"]: entry["model"] for entry in project.get("optical_models", [])}
    groups, signature, path = [], [], []
    for element in reply["elements"]:
        for group in element.get("members", [element]):
            kind, efl = group["model_kind"], group["efl_mm"]
            model = models.get(group["model"], {})
            media = model.get("media", [])
            prefix = element["instance_id"] + "/"
            if "member_id" in group:
                prefix += group["member_id"] + "-"
            if kind == "APERTURE_STOP":
                path.append(prefix + "stop:aperture_stop")
            elif kind == "SURFACE_SEQUENCE" and model:
                faces = model["surfaces"]
                for face in (reversed(faces) if group["turned"] else faces):
                    path.append(prefix + face["surface_id"] + ":refract")
            else:
                return {"error": f"expected native refractors and stops, got {kind}"}
            sign = 0 if efl is None else (1 if efl > 0 else -1)
            signature.append([kind, len(media), sign])
            groups.append({"component": element["instance_id"], "member": group.get("member_id"),
                           "model_id": group["model"], "media": media, "power_per_mm": 1 / efl if efl else 0.0})
    if not any(item[0] == "SURFACE_SEQUENCE" for item in signature):
        return {"error": "no refractive group on the selected path"}
    return {"system": reply["system"], "groups": groups, "signature": signature, "direct_path": path}


def _trace(project: dict, request: dict, plane: str, out: Path, direct: list[str] | None,
           pattern_dir: Path) -> dict:
    from os_optics.results import load_run

    record = wc.run_sample(project, out, pattern_files=pattern_files.find(project, pattern_dir)[0])
    result = {k: record.get(k) for k in ("identity", "execution", "status", "requirements", "targets", "in_model_scope",
                                         "model_scope_issues", "out_of_model_issues", "issues", "error", "seconds")}
    arrivals = []
    if record.get("run_dir"):
        for row in load_run(record["run_dir"]).arrivals(monitor=plane):
            if (row["source_id"] == request["source_id"]
                    and math.isclose(row["wavelength_nm"], request["wavelength_nm"], rel_tol=1e-10)):
                fields = ("path_id", "source_id", "wavelength_nm", "lineage", "power_W", "pupil_ray_count",
                          "pupil_rays_arrived", "pupil_rms_radius_mm", "within_acceptance", "fo_reflection_count")
                path = [event for event in row["lineage"] if not event.endswith(":observe")]
                arrivals.append({"on_path": bool(direct) and path == direct, **{k: row.get(k) for k in fields}})
    result.update(plane=plane, arrivals=arrivals)
    return result


def _exit(result: dict, recovery: dict) -> tuple[str, str]:
    trace, final, search = result["trace"], result["final"], result.get("search")
    if trace["error"]:
        return "INCOMPLETE", "TRACE_REFUSED"
    if not trace["execution"]["complete"]:
        return "PARTIAL", "PARTIAL_TRACE"
    if not trace["in_model_scope"]:
        return "OUT_OF_MODEL_SCOPE", "OUT_OF_MODEL_SCOPE"
    if "error" in final:
        return "INCOMPLETE", "PARAXIAL_REFUSED"
    if search:
        if search["status"] == "NO_FEASIBLE":
            return "NO_FEASIBLE", "NO_FEASIBLE"
        if search["verification"]["reproduction"]["status"] != "REPRODUCED":
            return "INCOMPLETE", "REPRODUCTION_MISMATCH"
        if not all(row["agree"] for row in result["comparisons"]):
            return "INCOMPLETE", "FIRST_ORDER_OUTSIDE_TOLERANCE"
    if not any(a["on_path"] and (a["pupil_rays_arrived"] or 0) > 0 and a["within_acceptance"] is not False
               for a in trace["arrivals"]):
        return "INCOMPLETE", "NO_DIRECT_PUPIL_ARRIVAL"
    return "COMPLETED", "RECOVERED" if recovery else "TRACED"


def _publish(result: dict, out: Path, branch: str, workspace: Path | None, parent: str | None) -> dict:
    """A separate solution with the pinned parent, or a new root. Never move a pre-existing solution."""
    from .tree import api

    expect = "none"
    if parent is None and result["origin"]["project_hash"] != (result["trace"]["identity"] or {}).get("project_hash"):
        root = api.commit(out / "origin.json", workspace=workspace, branch=branch, parents=[], expect_head="none",
                          message="Lens starting point", mark=False)
        parent = expect = root["node_id"]
    artifacts = [("architecture", out / "architecture.json"), ("origin", out / "origin.json")]
    for role, name in (("edits", "edits.json"), ("material-edit", "materials.json"),
                       ("optimize-result", "recovery/result.json"), ("optimize-history", "recovery/history.jsonl"),
                       ("optimize-spec", "recovery/spec.json")):
        if (out / name).is_file():
            artifacts.append((role, out / name))
    run_path = out / "trial/run"
    node = api.commit(out / "trial/project.json", workspace=workspace, branch=branch, expect_head=expect,
                      parents=[parent] if parent else [], artifacts=artifacts,
                      run=run_path if result["trace"]["error"] is None else None,
                      message=f"Lens starting point: {result['reason']}", mark=False)
    return {"node_id": node["node_id"], "parent": parent, "branch": node["branch"]}


def run(spec: dict, out_dir: str | Path, *, spec_dir: str | Path = ".", branch: str | None = None,
        workspace: Path | None = None, parent: str | None = None) -> dict:
    """Run a single origin. Retain the rejected request or the trial and all of its checks in a fresh directory."""
    if not isinstance(spec, dict):
        raise _invalid("expected a JSON object")
    if branch is None and (workspace is not None or parent is not None):
        raise _invalid("workspace and parent require a new branch")
    if branch is not None:
        from .tree import api, store

        store.check_branch(branch)
        if parent is not None:
            if "groups" in spec:
                raise _invalid("a power profile has no donor node")
            parent = api.resolve(parent, workspace=workspace)
    recovery, varying = _recovery(spec.get("recovery"))
    mutations, materials = spec.get("mutations", []), spec.get("materials", [])
    if (not isinstance(mutations, list) or not all(isinstance(m, dict) for m in mutations)
            or not isinstance(materials, list)):
        raise _invalid("materials and mutations must be arrays")
    substitutions = [m for m in mutations if m.get("op") == "substitute"]
    if substitutions != mutations[:len(substitutions)] or (materials and not substitutions):
        raise _invalid("put material substitutions before geometry and use materials only with substitutions")
    out = wc.prepare_output(out_dir, False)
    report = out / "architecture.json"
    result: dict[str, Any] = {"inputs": {k: v for k, v in spec.items() if k not in ("project", "lens")},
                              "parent": parent, "stage": "origin"}
    try:
        project, request, plane, origin, data = _origin(spec, Path(spec_dir))
        result["origin"] = origin
        pattern_dir = _pattern_dir(spec, Path(spec_dir))
        if parent:
            base = api.show(parent, project=True, workspace=workspace)
            if wc.check(base, pattern_dir).get("project_hash") != origin["project_hash"]:
                raise wc.WorkflowError("DONOR_MISMATCH", "the parent node does not contain the origin Project")
        pattern_files.carry(project, pattern_dir, out)
        if data is not None:
            (out / "origin.json").write_bytes(data)
        else:
            wc.write_json(out / "origin.json", project)
        source = _configured(project, origin.get("configuration"))
        origin["first_order"] = _measure(source, request)
        if substitutions:
            result["stage"] = "materials"
            candidate = lens_mutations.material_stage(project, request["components"], materials, substitutions)
            result["materials_sha256"] = wc.sha256_file(wc.write_json(out / "materials.json", candidate))
            source = _configured(candidate, origin.get("configuration"))
            result["material_check"] = optimize._base_identity(source, pattern_dir)
            varying.extend(m["model_id"] for m in substitutions)
        result["stage"] = "mutation"
        trial, components, edits = lens_mutations.mutate(
            source, request["components"], mutations[len(substitutions):], varying=tuple(varying),
            pattern_dir=pattern_dir)
        if edits:
            result["ops_digest"] = edits["ops_digest"]
            wc.write_json(out / "edits.json", edits)
        request = dict(request, components=components)
        start = _measure(trial, request) if edits or substitutions else origin["first_order"]
        result.update(request=request, start=start)
        if recovery:
            result["stage"] = "recovery"
            trial, result["search"] = _recover(trial, request, recovery, out / "recovery", pattern_dir)
        result["stage"] = "verification"
        final = result["final"] = _measure(trial, request) if recovery else result["start"]
        result["comparisons"] = [
            wc.compare_value(q, "mm", final.get("system", {}).get(q), recovery[q]["goal"],
                                          abs_tol=recovery[q]["tolerance"], method="Engine paraxial")
            for q in ("efl_mm", "bfl_mm") if q in recovery
        ]
        result["trace"] = _trace(trial, request, plane, out / "trial", final.get("direct_path"),
                                 pattern_dir)
        result["status"], result["reason"] = _exit(result, recovery)
    except wc.WorkflowError as exc:
        wc.write_json(report, {**result, "status": "REFUSED", "error": exc.as_dict()})
        raise
    wc.write_json(report, result)
    if branch is not None:
        result["commit"] = _publish(result, out, branch, workspace, parent)
        wc.write_json(out / "commit.json", result["commit"])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = wc.ArgumentParser(prog="os-optics-kit architecture", description=__doc__,
                               formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path, help="one power profile or donor Project with edits and recovery bounds")
    parser.add_argument("--out", required=True, type=Path, help="new or empty output directory")
    parser.add_argument("--branch", help="record the attempt on a new design-tree solution")
    parser.add_argument("--parent", help="existing donor node or ref, checked against the starting Project")
    parser.add_argument("--workspace", type=Path, help="workspace containing the design tree")

    def workflow() -> dict:
        args = parser.parse_args(argv)
        result = run(wc.read_json(args.spec), args.out, spec_dir=args.spec.parent,
                     branch=args.branch, workspace=args.workspace, parent=args.parent)
        return {"status": result["status"], "reason": result["reason"],
                "signature": result["final"].get("signature"), "counts": result.get("search", {}).get("counts"),
                "report": (args.out / "architecture.json").as_posix(), "commit": result.get("commit")}

    return wc.emit(lambda: wc.refuse_denied_output(workflow), {**wc.WORKFLOW_EXIT_CODES, "INCOMPLETE": 2, "PARTIAL": 3})


if __name__ == "__main__":
    raise SystemExit(main())
