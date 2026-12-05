"""Install the built Kit wheel as a user does, then import CAD files with the installed commands and run the CAD tests.

python scripts/cad_install_smoke.py --dist DIST --out OUT [--engine-version VERSION --engine-sha256 DIGEST]
                                    [--engine-wheel WHEEL]

In a new virtual environment pip installs the one Kit wheel in DIST with its dependencies: the CAD backend
(cadquery-ocp-novtk) and the Engine come through the Kit's dependency metadata, the Engine held to the selected one as
scripts/check_prescription_dist.py holds it (the candidate wheel, else exactly the published release, with the
selected SHA-256). Then `pip check`; the installed `os-optics-kit cad inspect` of a STEP lens, an IGES part and an STL
part; `cad import` of the STEP lens and of a lens in its mount with a material file, each Project traced by
`os-optics project run` and read back by `os-optics-kit summary` (an Engine without facet bodies refuses the lens in its
mount as ENGINE_FACET_BODIES_REQUIRED, recorded as `assembly`); last, the CAD tests of this checkout
(tests/test_cad_*.py) against the installed wheel with OS_OPTICS_KIT_REQUIRE_CAD=1, so a missing backend fails them.
No catalog is read: an empty catalog store and no automatic catalog access.

The fixtures are the files of tests/data/cad/ that FIXTURES names by role; an "install_smoke" object in
tests/data/cad/fixtures.json names them instead (role -> file name).

Every command's output is kept in OUT/steps/ and listed in OUT/transcript.jsonl. Prints one compact JSON document
(status PASS or FAIL, the installed versions, the CAD test files, every failed check), also written to
OUT/cad-install.json. Exit 0 when every check holds, 1 when one fails, 4 when the request is refused (OUT exists, DIST
holds no Kit wheel or several, a fixture is missing; JSON error on stderr), 2 for a malformed argument.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import venv

try:
    from scripts.check_prescription_dist import SHA256, VERSION, engine_constraint, engine_problems, installed_digest
except ImportError:  # run as a script: scripts/ is on sys.path
    from check_prescription_dist import (  # type: ignore[no-redef]
        SHA256, VERSION, engine_constraint, engine_problems, installed_digest)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tests" / "data" / "cad"
#: role -> file name in tests/data/cad/ (an "install_smoke" object in fixtures.json there overrides each role)
FIXTURES = {
    "step_lens": "biconvex.step",
    "iges_part": "plano_concave_brep.igs",
    "stl_part": "ring_mount_binary.stl",
    "assembly": "lens_in_mount.step",
}
#: The glass of the imported lenses: a Project model material written by the smoke (no catalog is read).
MATERIAL = {"material_id": "SMOKE_CROWN", "display_name": "Constant-index crown glass of the CAD install smoke",
            "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": "1.5168"},
            "valid_band_nm": {"min_nm": "400", "max_nm": "1000", "status": "DECLARED"},
            "absorption_coefficient_per_mm": "0"}
#: The refusal of a lens in its mount by an Engine that checks a mechanical part as its box (no facet bodies).
NO_FACET_BODIES = "ENGINE_FACET_BODIES_REQUIRED"
BACKEND = "cadquery-ocp-novtk"
EXIT_OK, EXIT_FAILED, EXIT_REFUSED = 0, 1, 4


class Refused(Exception):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.details = code, details


def fixtures(directory: Path = FIXTURE_DIR) -> dict[str, Path]:
    """The fixture of each role: FIXTURES, with the names fixtures.json gives in its "install_smoke" object; refused
    when the manifest is unreadable or a file is missing."""
    names = dict(FIXTURES)
    manifest = directory / "fixtures.json"
    if manifest.is_file():
        try:
            names.update(json.loads(manifest.read_text("utf-8")).get("install_smoke") or {})
        except (ValueError, AttributeError, TypeError) as exc:
            raise Refused("FIXTURES_UNREADABLE", f"{manifest}: {exc}", path=str(manifest)) from exc
    files = {role: directory / names[role] for role in FIXTURES}
    missing = sorted(role for role, path in files.items() if not path.is_file())
    if missing:
        raise Refused("FIXTURE_MISSING", f"no fixture file for {', '.join(missing)} in {directory}",
                      fixtures={role: files[role].name for role in missing})
    return files


def install_problems(report: dict, *, engine_wheel: Path | None, engine_version: str | None,
                     engine_sha256: str | None) -> tuple[dict[str, str], list[str]]:
    """The versions pip installed (name -> version) and why the install is not the one a user of the Kit wheel gets:
    the Kit requested, the Engine (the selected one) and the CAD backend through the Kit's dependency metadata."""
    installed = {item["metadata"]["name"]: item for item in report.get("install") or []}
    versions = {name: item["metadata"]["version"] for name, item in installed.items()}
    problems = []
    kit = installed.get("os-optics-kit")
    if kit is None or not kit.get("requested"):
        problems.append("pip did not install the requested Kit wheel")
    for name in ("os-optics", BACKEND):
        item = installed.get(name)
        if item is None:
            problems.append(f"pip did not install {name} through the Kit's dependency metadata")
        elif item.get("requested"):
            problems.append(f"{name} was requested; it must come through the Kit's dependency metadata")
    engine = installed.get("os-optics")
    if engine is not None:
        if engine_wheel and installed_digest(engine) != hashlib.sha256(engine_wheel.read_bytes()).hexdigest():
            problems.append("pip resolved a different Engine artifact than the supplied candidate wheel")
        problems += engine_problems(engine, version=engine_version, sha256=engine_sha256)
    return versions, problems


def inspect_problems(report: dict, expected_format: str, body_kind: str, surface_kind: str | None = None) -> list[str]:
    """Why an inspect report is not the expected reading: its status, format, bodies of the expected kind and, for
    an analytic file, a face on the expected analytic surface (read through the backend, not a mesh)."""
    problems = []
    if report.get("status") != "INSPECTED":
        problems.append(f"status {report.get('status')}, expected INSPECTED")
    if report.get("format") != expected_format:
        problems.append(f"format {report.get('format')}, expected {expected_format}")
    bodies = report.get("bodies") or []
    if not bodies:
        problems.append("no body read")
    elif any(body.get("kind") != body_kind for body in bodies):
        problems.append(f"body kinds {sorted({str(body.get('kind')) for body in bodies})}, expected {body_kind}")
    if surface_kind and not any(surface_kind in (body.get("surface_kinds") or ()) for body in bodies):
        problems.append(f"no face on a {surface_kind}")
    return problems


def import_problems(report: dict, *, mechanics: bool) -> list[str]:
    """Why an import report is not a complete import of a lens (with a probe beam), and of its mount when
    ``mechanics``: every body imported, a LENS element, the mount as an absorbing facet solid."""
    problems = []
    if report.get("status") != "IMPORTED":
        problems.append(f"status {report.get('status')}, expected IMPORTED")
    left = [body.get("body_id") for body in report.get("bodies") or [] if not body.get("imported")]
    if left or not report.get("bodies"):
        problems.append(f"bodies not imported: {left or 'none read'}")
    if "LENS" not in [element.get("kind") for element in report.get("elements") or []]:
        problems.append("no LENS element")
    if not report.get("probe"):
        problems.append("no probe beam")
    if mechanics and not any(part.get("triangles") for part in report.get("mechanics") or []):
        problems.append("no mechanical facet solid")
    return problems


def trace_problems(summary: dict) -> list[str]:
    """Why a traced run (`os-optics-kit summary` of its run directory) did not carry the probe to the observation."""
    problems = []
    outcome = ((summary.get("outcome") or {}).get("execution") or {}).get("outcome")
    if outcome != "COMPLETED":
        problems.append(f"execution {outcome}, expected COMPLETED")
    if not (summary.get("integrity") or {}).get("consistent"):
        problems.append("inconsistent run directory")
    if not sum(row.get("arrival_count") or 0 for row in summary.get("observations") or []):
        problems.append("no ray arrived at an observation")
    return problems


class Environment:
    """A new virtual environment and a runner of its commands that keeps each command's output in OUT/steps/."""

    def __init__(self, work: Path, out: Path):
        self.out, self.count = out, 0
        self.failures: list[dict] = []
        venv.EnvBuilder(with_pip=True).create(work / "venv")
        self.scripts = work / "venv" / ("Scripts" if os.name == "nt" else "bin")
        catalog = work / "catalog-store"
        catalog.mkdir()
        self.env = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
        self.env.update(PYTHONNOUSERSITE="1", OPENSCI_CATALOG_DIR=str(catalog), OPENSCI_CATALOG_CHECK_INTERVAL="0")
        (out / "steps").mkdir(parents=True)

    def run(self, step: str, command: str, *args: str, cwd: Path | None = None,
            env: dict[str, str] | None = None, refusal: str | None = None) -> tuple[int, dict]:
        """Run one command of the environment; returns its exit code and the JSON document of its stdout (else of
        its stderr, a refusal; {} when neither is one). A nonzero exit is a failure, except a refusal whose error code
        is ``refusal``."""
        self.count += 1
        name = f"{self.count:02d}-{step}"
        executable = self.scripts / (command + ".exe" if os.name == "nt" else command)
        start = time.monotonic()
        done = subprocess.run([str(executable), *args], cwd=cwd or self.out, env={**self.env, **(env or {})},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", check=False)
        for suffix, text in ((".out.txt", done.stdout), (".err.txt", done.stderr)):
            if text:
                (self.out / "steps" / (name + suffix)).write_text(text, encoding="utf-8", newline="\n")
        with (self.out / "transcript.jsonl").open("a", encoding="utf-8", newline="\n") as transcript:
            transcript.write(json.dumps({"step": name, "argv": [command, *args], "exit": done.returncode,
                                         "seconds": round(time.monotonic() - start, 2)}) + "\n")
        document: dict = {}
        for text in (done.stdout, done.stderr):
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                document = parsed
                break
        refused = refusal is not None and (document.get("error") or {}).get("code") == refusal
        self.check(step, [] if done.returncode == 0 or refused else [f"exit {done.returncode}: {done.stderr[-400:]}"])
        return done.returncode, document

    def check(self, step: str, problems: list[str]) -> bool:
        self.failures += [{"step": step, "problem": problem} for problem in problems]
        return not problems


def _read(path: Path) -> dict:
    try:
        document = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def smoke(environment: Environment, wheel: Path, files: dict[str, Path], *, engine_wheel: Path | None = None,
          engine_version: str | None = None, engine_sha256: str | None = None) -> dict:
    """Install, import, trace and test (module docstring); the failures collect in ``environment.failures``."""
    e, out = environment, environment.out
    summary: dict = {"wheel": wheel.name}
    report = out / "install-report.json"
    options = []
    constraint = engine_constraint(engine_wheel, engine_version)
    if constraint:
        (out / "engine-constraint.txt").write_text(constraint, encoding="utf-8")
        options = ["--constraint", str(out / "engine-constraint.txt")]
    code, _ = e.run("install", "python", "-m", "pip", "install", "--report", str(report), *options, str(wheel))
    if code:
        return summary
    versions, problems = install_problems(_read(report), engine_wheel=engine_wheel, engine_version=engine_version,
                                          engine_sha256=engine_sha256)
    summary["installed"] = {name: versions.get(name) for name in ("os-optics-kit", "os-optics", BACKEND)}
    e.check("install", problems)
    e.run("pip-check", "python", "-m", "pip", "check")

    for role, expected in (("step_lens", ("STEP", "SOLID", "sphere")), ("iges_part", ("IGES", "SOLID", None)),
                           ("stl_part", ("STL", "MESH", None))):
        path = out / f"inspect-{role}.json"
        code, _ = e.run(f"inspect-{role}", "os-optics-kit", "cad", "inspect", str(files[role]), "--report", str(path))
        if not code:
            e.check(f"inspect-{role}", inspect_problems(_read(path), *expected))

    material = out / "material.json"
    material.write_text(json.dumps(MATERIAL), encoding="utf-8")
    for role, mechanics in (("step_lens", False), ("assembly", True)):
        project, path, run_dir = out / f"{role}.project.json", out / f"{role}.cad-report.json", out / f"{role}-run"
        code, refused = e.run(f"import-{role}", "os-optics-kit", "cad", "import", str(files[role]), "--out", str(project),
                              "--report", str(path), "--material", str(material),
                              refusal=NO_FACET_BODIES if mechanics else None)
        if code and mechanics and (refused.get("error") or {}).get("code") == NO_FACET_BODIES:
            summary["assembly"] = NO_FACET_BODIES
            continue
        if code or not e.check(f"import-{role}", import_problems(_read(path), mechanics=mechanics)):
            continue
        code, _ = e.run(f"run-{role}", "os-optics", "project", "run", str(project), "--out-dir", str(run_dir))
        if not code:
            code, traced = e.run(f"summary-{role}", "os-optics-kit", "summary", str(run_dir))
            if not code:
                e.check(f"trace-{role}", trace_problems(traced))

    tests = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_cad_*.py"))
    summary["tests"] = tests
    if e.check("tests", [] if tests else ["no tests/test_cad_*.py in the checkout"]):
        code, _ = e.run("pytest-install", "python", "-m", "pip", "install", "pytest>=8.4")
        if not code:
            e.run("tests", "python", "-m", "pytest", *tests, "-p", "no:cacheprovider",
                  f"--junitxml={out / 'cad-tests.xml'}", cwd=ROOT, env={"OS_OPTICS_KIT_REQUIRE_CAD": "1"})
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cad_install_smoke.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--dist", type=Path, required=True, help="directory holding the one Kit wheel")
    parser.add_argument("--out", type=Path, required=True, help="a new directory for the outputs")
    parser.add_argument("--engine-wheel", type=Path, help="candidate Engine wheel to make available to the resolver")
    parser.add_argument("--engine-version", help="the selected Engine version (installed exactly without a wheel)")
    parser.add_argument("--engine-sha256", help="the SHA-256 of the selected Engine artifact")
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
    start = time.monotonic()
    try:
        if args.out.exists():
            raise Refused("OUTPUT_EXISTS", f"{args.out} exists; name a new directory", path=str(args.out))
        wheels = sorted(args.dist.glob("os_optics_kit-*.whl"))
        if len(wheels) != 1:
            raise Refused("WHEEL_NOT_ONE", f"{args.dist} holds {len(wheels)} Kit wheels; expected one",
                          wheels=[path.name for path in wheels])
        files = fixtures()
    except Refused as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc), **exc.details}}), file=sys.stderr)
        return EXIT_REFUSED
    out = args.out.resolve()
    with tempfile.TemporaryDirectory(prefix="cad-install-", ignore_cleanup_errors=True) as work:
        environment = Environment(Path(work), out)
        summary = smoke(environment, wheel=wheels[0].resolve(), files=files, engine_wheel=engine_wheel,
                        engine_version=args.engine_version, engine_sha256=args.engine_sha256)
    failures = environment.failures
    document = {"status": "FAIL" if failures else "PASS", **summary,
                "python": platform.python_version(), "platform": f"{sys.platform}-{platform.machine()}",
                "commands": environment.count, "failures": failures, "seconds": round(time.monotonic() - start, 1)}
    (out / "cad-install.json").write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(document, separators=(",", ":")))
    return EXIT_FAILED if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
