"""Install each Kit distribution in a fresh venv and trace all three real sequential formats."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import venv


def check_distribution(archive: Path, fixtures: Path, engine_wheel: Path | None, work: Path) -> None:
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

    # Select the integration build even when a published release shares its version.
    # Installing Kit alone must still pull in the Engine through its dependency metadata.
    report = work / "install.json"
    options = []
    if engine_wheel:
        constraint = work / "engine-constraint.txt"
        constraint.write_text(f"os-optics @ {engine_wheel.as_uri()}\n", encoding="utf-8")
        options = ["--constraint", str(constraint)]
    run("python", "-m", "pip", "install", "--report", str(report), *options, str(archive))
    run("python", "-m", "pip", "check")
    installed = {item["metadata"]["name"]: item for item in json.loads(report.read_text("utf-8"))["install"]}
    kit = installed["os-optics-kit"]
    engine = installed["os-optics"]
    if engine["requested"] or not kit["requested"]:
        raise RuntimeError("The Engine must be installed through the Kit distribution's dependency metadata")
    if engine_wheel:
        digest = engine["download_info"]["archive_info"]["hashes"]["sha256"]
        if digest != hashlib.sha256(engine_wheel.read_bytes()).hexdigest():
            raise RuntimeError("pip resolved a different Engine artifact than the supplied candidate wheel")
    print(f"{archive.name}: installed Kit {kit['metadata']['version']} and Engine {engine['metadata']['version']}", flush=True)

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True, help="directory containing one Kit wheel and one Kit sdist")
    parser.add_argument("--fixtures", type=Path, required=True, help="Engine tests/fixtures at the paired revision")
    parser.add_argument("--engine-wheel", type=Path, help="candidate wheel to make available to the normal resolver")
    args = parser.parse_args()
    for pattern in ("os_optics_kit-*.whl", "os_optics_kit-*.tar.gz"):
        archive, = args.dist.resolve().glob(pattern)
        with tempfile.TemporaryDirectory(prefix="prescription-dist-") as directory:
            check_distribution(archive, args.fixtures.resolve(), args.engine_wheel.resolve() if args.engine_wheel else None,
                               Path(directory))


if __name__ == "__main__":
    main()
