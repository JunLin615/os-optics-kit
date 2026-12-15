"""Render kit/engine alignment results and optionally report a new observation as a GitHub issue.

Reading and rendering are offline. GitHub is contacted only with --publish, a maintainer's local action with
GH_TOKEN or GITHUB_TOKEN set; no CI workflow publishes.
"""

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shlex
import sys
from urllib import request


def read_report(path):
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise ValueError("Expected an alignment report object")
    if report.get("schema_version") != 1:
        raise ValueError("Expected alignment report schema_version 1")
    if report.get("status") not in {"PASS", "FAIL"}:
        raise ValueError("Expected alignment report status PASS or FAIL")
    if not isinstance(report.get("checks"), list):
        raise ValueError("Expected alignment report checks list")
    for check in report["checks"]:
        if not isinstance(check, dict):
            raise ValueError("Expected a check object")
        if check.get("status") not in {"PASS", "FAIL", "SKIPPED"}:
            raise ValueError("Unexpected check status")
        for field in ("name", "category"):
            if not isinstance(check.get(field), str):
                raise ValueError("Expected check " + field)
    # A malformed/missing baseline itself produces a useful setup failure report.
    if "baseline_version" not in report:
        raise ValueError("Expected alignment report baseline_version")
    for field in ("baseline_version", "installed_version", "candidate_version", "kit_version"):
        if report.get(field) is not None and not isinstance(report[field], str):
            raise ValueError("Expected optional version string: " + field)
    if not isinstance(report.get("requested_version", "baseline"), str):
        raise ValueError("Expected requested_version string")
    for field in ("catalog_source", "optional_checks", "engine_source", "kit_source", "selection"):
        if report.get(field) is not None and not isinstance(report[field], dict):
            raise ValueError("Expected optional object: " + field)
    return report


def observed_version(report):
    return report.get("installed_version") or report.get("candidate_version")


def failed_checks(report):
    return [check for check in report["checks"] if check["status"] == "FAIL"]


def observation_marker(report):
    """Ignore changing paths, timestamps and error wording when deduplicating."""
    failures = sorted({(check["name"], check["category"])
                       for check in failed_checks(report)})
    observation = {
        "version": observed_version(report) or "unresolved:" + report.get(
            "requested_version", "baseline"),
        "status": report["status"],
        "failures": failures,
    }
    digest = hashlib.sha256(json.dumps(
        observation, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    return "<!-- os-optics-kit-alignment:" + digest + " -->"


def needs_issue(report):
    if (report.get("engine_source") or {}).get("mode") == "local-wheel":
        return False
    version = observed_version(report)
    return (report["status"] == "FAIL" or bool(failed_checks(report))
            or bool(version and version != report["baseline_version"]))


def code_block(value):
    text = str(value)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return fence + "text\n" + text + "\n" + fence


def cell(value):
    if value is None:
        return "not recorded"
    return html.escape(str(value)).replace("|", "&#124;").replace("\n", "<br>")


def catalog_text(source):
    """Name the catalog source: an imported file is not a download from the service."""
    if not source:
        return None
    release = source.get("catalog_version")
    if source.get("mode") == "file":
        text = "imported file " + str(source.get("file"))
        if source.get("sha256"):
            text += " (sha256 " + source["sha256"] + ")"
    else:
        text = "pinned sync of " + str(source.get("release") or "the baseline release")
        if source.get("service_url"):
            text += " from " + source["service_url"]
    return text + (", active release " + release if release else ", no active release")


def kit_text(source, version):
    if not source:
        return version
    if source.get("mode") == "wheel":
        text = "wheel " + str(source.get("filename") or source.get("file"))
        if source.get("sha256"):
            text += " (sha256 " + source["sha256"] + ")"
    else:
        text = "source checkout"
    return (str(version) + " from " if version else "") + text


def render_summary(report, run_url="", artifact_url=""):
    selection = report.get("selection") or {}
    lines = [
        "## Engine alignment" + (" setup" if selection.get("setup_only") else "") + ": " + report["status"],
        "",
        "| Version | Value |",
        "| --- | --- |",
        "| Verified baseline | " + cell(report["baseline_version"]) + " |",
        "| Requested | " + cell(report.get("requested_version")) + " |",
        "| Resolved candidate | " + cell(report.get("candidate_version")) + " |",
        "| Installed engine | " + cell(report.get("installed_version")) + " |",
        "| Python | " + cell(report.get("python_version")) + " |",
        "| Engine source | " + cell((report.get("engine_source") or {}).get("mode", "pypi")) + " |",
        "| Engine artifact SHA-256 | " + cell((report.get("engine_source") or {}).get("sha256")) + " |",
        "| Kit | " + cell(kit_text(report.get("kit_source"), report.get("kit_version"))) + " |",
        "| Catalog | " + cell(catalog_text(report.get("catalog_source"))) + " |",
        "",
    ]
    if (report.get("engine_source") or {}).get("mode") == "local-wheel":
        lines += ["Local-wheel result. Alignment with the published engine needs a fresh PyPI installation "
                  "and a new check report.", ""]
    if run_url:
        lines += ["[Actions run](" + run_url + ")", ""]
    if artifact_url:
        lines += ["[Report, logs and workflow artifacts](" + artifact_url + ")", ""]
    elif run_url:
        lines += ["Artifacts are available in the Actions run when upload succeeds.", ""]
    if observed_version(report) != report["baseline_version"]:
        lines += [
            "baseline.json is unchanged. A passing candidate becomes the verified baseline only through a "
            "reviewed pull request.", "",
        ]
    lines += [
        "| Check | Category | Status | Exit code |",
        "| --- | --- | --- | --- |",
    ]
    for check in report["checks"]:
        status = check["status"]
        if status == "SKIPPED" and check.get("blocked_by"):
            status += " (blocked by " + check["blocked_by"] + ")"
        elif status == "SKIPPED" and check.get("requires_python"):
            status += " (requires Python >= " + check["requires_python"] + ")"
        lines.append("| " + " | ".join(cell(value) for value in (
            check["name"], check["category"], status, check.get("exit_code"))) + " |")
    optional = (report.get("optional_checks") or {}).get("not_selected") or []
    left_out = selection.get("left_out") or []
    if selection.get("setup_only"):
        lines += ["", "Setup only (--setup-only): the environment and the catalog were prepared; no check from "
                  "alignment-checks.json ran."]
    else:
        if optional:
            lines += ["", "Optional checks not selected (`--optional NAME` or `--optional all`): "
                      + cell(", ".join(optional))]
        if left_out:
            lines += ["", "Default checks left out by --only/--skip: " + cell(", ".join(left_out))]

    for check in failed_checks(report):
        lines += ["", "### Failed check: " + cell(check["name"]), ""]
        command = check.get("command") or []
        if command:
            lines += ["Command:", "", code_block(shlex.join(command)), ""]
        error = check.get("error") or "Process returned exit code " + str(
            check.get("exit_code"))
        lines += ["Error:", "", code_block(error), ""]
        for stream in ("stdout", "stderr"):
            if check.get(stream):
                lines.append(stream + " log in artifact: " + cell(check[stream]))

    reproduction = ["python", "scripts/check_alignment.py", "--out", "run-alignment"]
    engine = report.get("engine_source") or {}
    if engine.get("mode") == "local-wheel":
        reproduction += ["--engine-wheel", engine.get("filename") or "os_optics-VERSION-py3-none-any.whl"]
        if engine.get("sha256"):
            reproduction += ["--engine-sha256", engine["sha256"]]
    else:
        requested = report.get("requested_version", "baseline")
        version = observed_version(report) or requested
        # An explicit pin to the verified version still matters when the default selects a candidate.
        if version != "baseline" and (requested != "baseline" or version != report.get("baseline_version")):
            reproduction += ["--engine", version]
    kit = report.get("kit_source") or {}
    if kit.get("mode") == "wheel":
        reproduction += ["--kit-wheel", kit.get("filename") or "os_optics_kit-VERSION-py3-none-any.whl"]
    source = report.get("catalog_source") or {}
    if source.get("mode") == "file" and source.get("file"):
        reproduction += ["--catalog-file", source["file"]]
        if source.get("expected_sha256"):
            reproduction += ["--catalog-sha256", source["expected_sha256"]]
    elif source.get("release_requested"):
        reproduction += ["--catalog-release", source["release_requested"]]
        if source.get("expected_sha256"):
            reproduction += ["--catalog-sha256", source["expected_sha256"]]
    for name in (report.get("optional_checks") or {}).get("requested") or []:
        reproduction += ["--optional", name]
    for option in ("only", "skip"):
        for name in selection.get(option) or []:
            reproduction += ["--" + option, name]
    if selection.get("setup_only"):
        reproduction.append("--setup-only")
    lines += ["", "### Reproduce", "", code_block(shlex.join(reproduction)), ""]
    return "\n".join(lines)


class GitHubIssues:
    """Small REST client; scans closed issues too, without comments or reopenings."""

    def __init__(self, repository, token, api_url="https://api.github.com", opener=None):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise ValueError("Expected GitHub repository owner/name")
        self.url = api_url.rstrip("/") + "/repos/" + repository + "/issues"
        self.token = token
        self.opener = opener or request.urlopen

    def send(self, url, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + self.token,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "os-optics-kit-alignment",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = request.Request(url, data=data, headers=headers)
        with self.opener(req, timeout=30) as response:
            return json.load(response)

    def find(self, marker):
        page = 1
        while True:
            issues = self.send(self.url + "?state=all&per_page=100&page=" + str(page))
            for issue in issues:
                if "pull_request" not in issue and marker in (issue.get("body") or ""):
                    return issue
            if len(issues) < 100:
                return None
            page += 1

    def create(self, title, body):
        return self.send(self.url, {"title": title, "body": body})


def publish_report(report, github, run_url="", artifact_url="", known=None):
    if not needs_issue(report):
        return {"action": "none", "url": None}
    marker = observation_marker(report)
    if known is not None and marker in known:
        return {"action": "existing", "url": known[marker]}
    existing = github.find(marker)
    if existing:
        if known is not None:
            known[marker] = existing["html_url"]
        return {"action": "existing", "url": existing["html_url"]}
    version = observed_version(report) or "unresolved " + report.get(
        "requested_version", "baseline")
    finding = "checks failed" if report["status"] == "FAIL" else "new unverified version"
    title = "[engine alignment] os-optics " + version + ": " + finding
    body = "\n\n".join([
        marker,
        "Compatibility observation of the kit with a released os-optics. baseline.json changes "
        "only through a reviewed pull request.",
        render_summary(report, run_url, artifact_url),
    ])
    created = github.create(title, body)
    if known is not None:
        known[marker] = created["html_url"]
    return {"action": "created", "url": created["html_url"]}


def write_summary(text, destination):
    if destination:
        with destination.open("a", encoding="utf-8") as target:
            target.write(text)
    else:
        print(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--summary", type=Path, help="Append Markdown to this file")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--artifact-url", default="")
    parser.add_argument("--publish", action="store_true",
                        help="Create a novel observation issue (a maintainer's local action; needs GH_TOKEN or "
                             "GITHUB_TOKEN)")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)
    status = 0
    loaded = []
    for path in args.reports:
        try:
            report = read_report(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            summary = "## Engine alignment report unavailable\n\n" + code_block(exc) + "\n"
            if args.run_url:
                summary += "\n[Inspect the Actions run](" + args.run_url + ")\n"
            write_summary(summary, args.summary)
            print(summary, file=sys.stderr)
            status = 1
            continue
        write_summary(render_summary(report, args.run_url, args.artifact_url), args.summary)
        loaded.append(report)
    if args.publish and loaded:
        publishable = []
        for report in loaded:
            if (report.get("engine_source") or {}).get("mode") == "local-wheel":
                print("Local-wheel reports are not release observations; publish from a PyPI check.",
                      file=sys.stderr)
                status = 1
            else:
                publishable.append(report)
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if publishable and not token:
            print("Publishing requires GH_TOKEN or GITHUB_TOKEN", file=sys.stderr)
            return 1
        if publishable:
            try:
                github = GitHubIssues(args.repository, token, os.environ.get(
                    "GITHUB_API_URL", "https://api.github.com"))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print("Could not publish alignment report: " + str(exc), file=sys.stderr)
                return 1
            known = {}
            for report in publishable:
                try:
                    print(json.dumps(publish_report(report, github, args.run_url,
                                                    args.artifact_url, known)))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    print("Could not publish alignment report: " + str(exc), file=sys.stderr)
                    status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
