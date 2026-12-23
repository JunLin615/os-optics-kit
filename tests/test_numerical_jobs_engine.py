"""One real Engine calculation under the numerical job runner, in every boundary this machine can prove."""
from __future__ import annotations

import json
import math
import os
import sys

import pytest

from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import JobRequest, Limits, Runner, boundary
from tests.workflow_fixtures import ENGINE_MISSING, HAS_ENGINE, ROOT

pytestmark = [pytest.mark.skipif(not HAS_ENGINE, reason=ENGINE_MISSING),
              pytest.mark.skipif(os.name != "posix", reason="numerical jobs need a POSIX system")]
PROJECT = ROOT / "cases/achromatic-imaging/project.json"
OPTIONS = {"components": ["OBJ"], "wavelength_nm": 587.56}
CODE = """
import json, sys
from os_optics.local import json_api
with open(sys.argv[1], encoding="utf-8") as file:
    result = json_api.paraxial_analysis(json.load(file), json.loads(sys.argv[2]))
print(json.dumps(result["system"]["efl_mm"]))
"""


@pytest.mark.parametrize("mode", ["local", "cgroup", "strict"])
def test_a_measured_optical_result_equals_the_direct_one(tmp_path, mode):
    from os_optics.local import json_api

    root = None if mode == "local" else boundary.own_cgroup()
    found, gaps = boundary.examine(mode, root)
    if found is None:
        pytest.skip(f"no {mode} boundary here: {', '.join(gaps)}")
    direct = json_api.paraxial_analysis(wc.read_json(PROJECT), OPTIONS)["system"]["efl_mm"]
    limits = Limits(budget_us=120_000_000, wall_limit_us=300_000_000)
    with Runner.create(tmp_path / "run", "optics", limits, boundary=mode, cgroup=root, grace_s=5) as runner:
        row = runner.run(JobRequest(run_id="optics", job="efl", kind="optics", input_sha256=wc.sha256_file(PROJECT),
                                    argv=[sys.executable, "-B", "-c", CODE, str(PROJECT), json.dumps(OPTIONS)]))
        assert row["status"] == "succeeded", (tmp_path / "run/executions" / row["execution"] / "stderr").read_text()
        value = json.loads(runner.result(row["execution"]).read_text())
        assert math.isfinite(value) and value == direct
        assert row["user_us"] + row["system_us"] > 100_000  # the Engine import alone costs more
        assert runner.status()["spent_us"] == row["user_us"] + row["system_us"]
