"""Install each Kit distribution in a fresh venv, trace all three real sequential formats and screen each imported
Project with ``os-optics-kit dfx check`` and the DFX profile packaged in the distribution.

python scripts/check_prescription_dist.py --dist DIST --fixtures FIXTURES
    # pip takes os-optics from the Kit's dependency range (what a user gets from that range)
python scripts/check_prescription_dist.py ... --engine-version VERSION --engine-sha256 DIGEST
    # the selected published Engine: pip installs exactly os-optics==VERSION through the Kit's dependency metadata,
    # and the job fails unless pip's install report has that version and the SHA-256 the CI gate resolved
python scripts/check_prescription_dist.py ... --engine-wheel WHEEL [--engine-version VERSION --engine-sha256 DIGEST]
    # a candidate wheel (Engine main in CI), selected by a direct-URL constraint and compared with its own digest
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import venv

VERSION = re.compile(r"\d+(?:\.\d+)+(?:a\d+|b\d+|rc\d+|\.post\d+|\.dev\d+)?")
SHA256 = re.compile(r"[0-9a-f]{64}")
#: Seconds before the install of a published Engine is tried again: pip's index view can lack a release for a few
#: minutes after PyPI's JSON API has it.
INDEX_WAITS_S = (30, 90)


def engine_constraint(engine_wheel: Path | None, engine_version: str | None) -> str | None:
    """The constraint that selects the Engine without requesting it: the candidate wheel, else the exact release."""
    if engine_wheel:
        return f"os-optics @ {engine_wheel.as_uri()}\n"
    if engine_version:
        return f"os-optics=={engine_version}\n"
    return None


def installed_digest(item: dict) -> str | None:
    """The SHA-256 of the artifact pip installed, from its --report entry (direct URL or index download)."""
    archive = (item.get("download_info") or {}).get("archive_info") or {}
    digest = (archive.get("hashes") or {}).get("sha256")
    if not digest and str(archive.get("hash") or "").startswith("sha256="):
        digest = archive["hash"].split("=", 1)[1]
    return digest if isinstance(digest, str) and SHA256.fullmatch(digest) else None


def engine_problems(engine: dict, *, version: str | None, sha256: str | None) -> list[str]:
    """Why the Engine pip installed is not the selected one: another version or another artifact."""
    problems = []
    installed = engine["metadata"]["version"]
    if version and installed != version:
        problems.append(f"pip installed os-optics {installed}, the selected Engine is {version}")
    if sha256:
        digest = installed_digest(engine)
        if digest != sha256:
            problems.append(f"pip installed an os-optics artifact with SHA-256 {digest or 'unknown'}, the selected "
                            f"Engine has {sha256}")
    return problems


def install(run, work: Path, archive: Path, engine_wheel: Path | None, engine_version: str | None,
            engine_sha256: str | None) -> tuple[dict, dict]:
    """Install one Kit distribution; the Engine comes through its dependency metadata, pinned when one is selected."""
    # Select the integration build even when a published release shares its version, and the selected release even
    # when the index has a newer one in the Kit's range. Installing Kit alone must still pull in the Engine through
    # its dependency metadata.
    report = work / "install.json"
    options = []
    constraint = engine_constraint(engine_wheel, engine_version)
    if constraint:
        path = work / "engine-constraint.txt"
        path.write_text(constraint, encoding="utf-8")
        options = ["--constraint", str(path)]
    command = ("python", "-m", "pip", "install", "--report", str(report), *options, str(archive))
    for wait in INDEX_WAITS_S if engine_version and not engine_wheel else ():
        try:
            run(*command)
            break
        except subprocess.CalledProcessError:
            print(f"pip could not install with os-optics {engine_version}; a new release may not be in its index yet. "
                  f"Trying again in {wait} s", flush=True)
            time.sleep(wait)
    else:
        run(*command)
    run("python", "-m", "pip", "check")
    installed = {item["metadata"]["name"]: item for item in json.loads(report.read_text("utf-8"))["install"]}
    kit = installed["os-optics-kit"]
    engine = installed["os-optics"]
    if engine["requested"] or not kit["requested"]:
        raise RuntimeError("The Engine must be installed through the Kit distribution's dependency metadata")
    if engine_wheel:
        if installed_digest(engine) != hashlib.sha256(engine_wheel.read_bytes()).hexdigest():
            raise RuntimeError("pip resolved a different Engine artifact than the supplied candidate wheel")
    problems = engine_problems(engine, version=engine_version, sha256=engine_sha256)
    if problems:
        raise RuntimeError(f"{archive.name}: not the selected Engine: " + "; ".join(problems))
    return kit, engine


def check_distribution(archive: Path, fixtures: Path, engine_wheel: Path | None, work: Path,
                       engine_version: str | None = None, engine_sha256: str | None = None) -> None:
    environment = work / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    scripts = environment / ("Scripts" if os.name == "nt" else "bin")
    env = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
    env.update(PYTHONNOUSERSITE="1", OPENSCI_CATALOG_DIR=str(work / "catalog-store"), OPENSCI_CATALOG_CHECK_INTERVAL="0")

    def run(command, *args, json_output=False):
        executable = scripts / (command + ".exe" if os.name == "nt" else command)
        result = subprocess.run([executable, *args], cwd=work, env=env, check=True, text=True,
                                stdout=subprocess.PIPE if json_output else None, encoding="utf-8")
        if json_output:
            return json.loads(result.stdout)

    kit, engine = install(run, work, archive, engine_wheel, engine_version, engine_sha256)
    print(f"{archive.name}: installed Kit {kit['metadata']['version']} and Engine {engine['metadata']['version']} "
          f"(SHA-256 {installed_digest(engine) or 'unknown'})", flush=True)

    screened = 0
    for filename, catalog, diameter_mm, arrivals in (
        ("zmx/Keck_f13.zmx", None, 10949.0, 2),
        ("len/kingslake.len", "len/catalog.json", 12.5, 6),
        ("seq/asphere.seq", None, 12.0, 3),
    ):
        source = fixtures / filename
        project = work / f"{source.stem}.project.json"
        run_dir = work / f"{source.stem}-run"
        options = ["--catalog", str(fixtures / catalog)] if catalog else []
        imported = run("os-optics-kit", "import-prescription", str(source), "--out", str(project), *options,
                       json_output=True)
        if imported["status"] != "IMPORTED" or Path(imported["project"]) != project:
            raise RuntimeError(f"{filename}: expected a saved Project at {project}")
        aperture = json.loads(project.read_text("utf-8"))["system_aperture"]
        if (aperture["kind"], aperture["value"]) != ("ENTRANCE_PUPIL_DIAMETER", diameter_mm):
            raise RuntimeError(f"{filename}: saved Project has the wrong system aperture: {aperture}")
        checked = run("os-optics", "project", "check", str(project), json_output=True)
        if checked["status"] != "ACCEPTED":
            raise RuntimeError(f"{filename}: reopened Project check failed: {checked}")
        run("os-optics", "project", "run", str(project), "--out-dir", str(run_dir), json_output=True)
        summary = run("os-optics-kit", "summary", str(run_dir), json_output=True)
        if summary["outcome"]["execution"]["outcome"] != "COMPLETED" or not summary["integrity"]["consistent"]:
            raise RuntimeError(f"{filename}: incomplete or inconsistent trace")
        monitors = {row["observation_id"]: row["arrival_count"] for row in summary["observations"]}
        if monitors != {"image": arrivals}:
            raise RuntimeError(f"{filename}: expected {arrivals} image arrivals, got {monitors}")
        print(f"{filename}: {arrivals} image arrivals in reopened Project", flush=True)
        screened += check_dfx(run, project, work / f"{source.stem}-dfx")
    if not screened:  # the Keck telescope has mirrors only; the other two Projects have lens elements
        raise RuntimeError("dfx check screened no lens element of the imported Projects")
    check_dfx_profile(run, work)


def check_dfx(run, project: Path, out: Path) -> int:
    """Screen an imported Project with the profile packaged in the distribution (DFM and DFT, read-only); the number
    of report rows."""
    before = project.read_bytes()
    checked = run("os-optics-kit", "dfx", "check", str(project), "--family", "dfm,dft", "--out", str(out),
                  json_output=True)
    if checked["status"] != "REPORTED" or checked["profile"]["id"] != "public-screening":
        raise RuntimeError(f"{project.name}: dfx check did not report with the packaged profile: {checked}")
    report = json.loads((out / "dfx.json").read_text("utf-8"))
    if report["inputs"]["source"]["kind"] != "PROJECT" or report["profile"]["profile_id"] != "public-screening":
        raise RuntimeError(f"{project.name}: dfx.json does not record the Project and the packaged profile")
    if project.read_bytes() != before:
        raise RuntimeError(f"{project.name}: dfx check changed its input")
    print(f"{project.name}: dfx check {checked['families']}, {len(report['rows'])} rows, with public-screening "
          f"{checked['profile']['version']}", flush=True)
    return len(report["rows"])


def check_dfx_profile(run, work: Path) -> None:
    """The packaged profile and its table form load from the installed distribution."""
    shown = run("os-optics-kit", "dfx", "profile", "show", json_output=True)
    listed = run("os-optics-kit", "dfx", "rules", "list", json_output=True)
    if shown["profile"]["profile_id"] != "public-screening" or not listed["rules"]:
        raise RuntimeError(f"the installed dfx profile is not the packaged public-screening one: {shown['profile']}")
    bundled = run("python", "-c", "import json; from importlib.resources import files; "
                  "print(json.dumps(str(files('os_optics_kit.dfx') / 'data' / 'public-screening.json')))",
                  json_output=True)
    run("os-optics-kit", "dfx", "profile", "export", "--profile", "public-screening", "--out", str(work / "dfx-table"),
        json_output=True)
    digests = set()
    for source in (bundled, str(work / "dfx-table")):
        validated = run("os-optics-kit", "dfx", "profile", "validate", source, json_output=True)
        if validated["status"] != "VALID":
            raise RuntimeError(f"{source}: the packaged dfx profile does not validate: {validated}")
        digests.add(validated["effective_digest"])
    if len(digests) != 1:
        raise RuntimeError("the packaged dfx profile and its exported table differ")
    print(f"dfx: {len(listed['rules'])} rules of the packaged profile validate as JSON and as tables", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dist", type=Path, required=True, help="directory containing one Kit wheel and one Kit sdist")
    parser.add_argument("--fixtures", type=Path, required=True, help="Engine tests/fixtures at the paired revision")
    parser.add_argument("--engine-wheel", type=Path, help="candidate wheel to make available to the normal resolver")
    parser.add_argument("--engine-version", help="the selected Engine version: without --engine-wheel pip installs "
                        "exactly os-optics==VERSION; the installed Engine must have this version")
    parser.add_argument("--engine-sha256", help="the SHA-256 of the selected Engine artifact: the installed Engine "
                        "must have it; an empty value (a selection without a digest) fails")
    args = parser.parse_args(argv)
    if args.engine_version is not None and not VERSION.fullmatch(args.engine_version):
        parser.error("--engine-version takes a release version such as 0.15.0")
    if args.engine_sha256 is not None:
        if not SHA256.fullmatch(args.engine_sha256):
            parser.error("--engine-sha256 takes 64 lower-case hexadecimal characters (the selected Engine has none)")
        if not (args.engine_version or args.engine_wheel):
            parser.error("--engine-sha256 needs --engine-version or --engine-wheel")
    engine_wheel = args.engine_wheel.resolve() if args.engine_wheel else None
    if engine_wheel and args.engine_sha256 and hashlib.sha256(engine_wheel.read_bytes()).hexdigest() != (
            args.engine_sha256):
        parser.error("--engine-wheel differs from --engine-sha256")
    for pattern in ("os_optics_kit-*.whl", "os_optics_kit-*.tar.gz"):
        archive, = args.dist.resolve().glob(pattern)
        with tempfile.TemporaryDirectory(prefix="prescription-dist-") as directory:
            check_distribution(archive, args.fixtures.resolve(), engine_wheel, Path(directory),
                               args.engine_version, args.engine_sha256)


if __name__ == "__main__":
    main()
