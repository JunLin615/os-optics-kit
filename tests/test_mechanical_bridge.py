"""Exercise the independent process boundary without installing OS Mech or a CAD kernel."""

import json
from pathlib import Path
import sys

import pytest

from os_optics_kit.mechanical import bridge

PACKET = {"path_ids": ["edge"]}
ROLES = {"ring R & 平": "obstacle"}


def test_unavailable_executable_and_bad_timeout(tmp_path):
    with pytest.raises(ValueError, match="OS Mech unavailable"):
        bridge.measure({}, PACKET, ROLES, executable=tmp_path / "missing")
    for bad in [True, -1, float("nan"), float("inf")]:
        with pytest.raises(ValueError, match="timeout"):
            bridge.measure({}, PACKET, ROLES, timeout=bad)


def test_python_and_portable_commands(monkeypatch, tmp_path):
    folder = tmp_path / "CAD 工具"
    monkeypatch.setattr(bridge.shutil, "which", lambda path: path)
    for program in (folder / "os-mech.cmd", folder / "runtime" / "python.exe"):
        assert bridge._command(program) == [str(folder / "runtime" / "python.exe"), "-I", "-B", "-X",
                                            "utf8", "-m", "os_mech"]
    assert bridge._command(folder / "os-mech.exe") == [str(folder / "os-mech.exe")]
    with pytest.raises(ValueError, match="batch"):
        bridge._command(folder / "other.bat")


def test_shared_pose_real_process(monkeypatch, tmp_path):
    script = tmp_path / "CAD 工具.py"
    script.write_text('''
import json, sys
from pathlib import Path

def load(name):
    return json.loads(Path(name).read_text(encoding="utf-8"))

_, action, design, *args, position = sys.argv
assert load(design) == {"a": 1}
assert position == "--position=ring R & 平=2"
report = dict(units="mm", assembly_id="a", pose_id="p", positions={"ring R & 平": 2},
              versions={"os-mech": "test"})
if action == "assembly":
    assert args[0] == "--requirements" and load(args[1]) == {"fit": 1}
    report.update(schema="os-mech/assembly-report/1", status="unknown")
    code = 3
elif action == "paths":
    assert load(args[0]) == {"path_ids": ["edge"]} and args[1] == "--roles"
    report.update(schema="os-mech/path-report/1", status="blocked", roles=load(args[2]),
                  input_id="DIGEST", paths=[{"id": "edge"}])
    code = 1
elif action == "gauges":
    assert load(args[0]) == {"gauges": [1]}
    report.update(schema="os-mech/gauge-report/1", status="pass")
    code = 0
else:
    assert action == "observe" and not args
    report.update(schema="os-mech/observation/1", observation_id="o")
    code = 0
print(json.dumps(report))
sys.exit(code)
'''.replace("DIGEST", bridge._identity(PACKET)), encoding="utf-8")
    monkeypatch.setattr(bridge, "_command", lambda path: [sys.executable, "-I", str(script)])
    reports = bridge.measure({"a": 1}, PACKET, ROLES, positions={"ring R & 平": 2}, requirements={"fit": 1},
                             gauges={"gauges": [1]}, observe=True)
    assert reports["paths"]["status"] == "blocked"
    assert reports["assembly"]["status"] == "unknown"
    assert reports["gauges"]["status"] == "pass"
    assert reports["observation"]["observation_id"] == "o"


@pytest.mark.parametrize(("update", "error"), [
    ({"pose_id": "other"}, "pose_id"),
    ({"positions": {"x": 1}}, "positions"),
    ({"roles": {}}, "paths and roles"),
    ({"input_id": "stale"}, "paths and roles"),
    ({"paths": []}, "manifest"),
    ({"units": "m"}, "Incompatible"),
    ({"status": "blocked"}, "exit status"),
    ({"status": "error", "error": {"code": "invalid_role"}}, "invalid_role"),
])
def test_inconsistent_evidence(monkeypatch, update, error):
    def reply(command, cwd, action, args, timeout):
        doc = dict(units="mm", assembly_id="a", pose_id="p", positions={}, versions={"os-mech": "test"})
        if action == "assembly":
            doc.update(schema="os-mech/assembly-report/1", status="not_run")
        else:
            assert action == "paths"
            doc.update(schema="os-mech/path-report/1", status="clear", roles=ROLES,
                       input_id=bridge._identity(PACKET), paths=[{"id": "edge"}])
            doc.update(update)
        return json.dumps(doc).encode(), 0
    monkeypatch.setattr(bridge, "_invoke", reply)
    with pytest.raises(ValueError, match=error):
        bridge.measure({}, PACKET, ROLES, executable=sys.executable)


@pytest.mark.parametrize(("code", "error", "timeout"), [
    ("import time; time.sleep(30)", "timed out", 0.1),
    ("print('X'*1000000)", "byte report limit", 10),
    ("print('not a document')", "invalid JSON", 10),
    ("print('[1e999]')", "invalid JSON", 10),
])
def test_bounded_reply(monkeypatch, tmp_path: Path, code, error, timeout):
    monkeypatch.setattr(bridge, "_MAX_BYTES", 1024)
    with pytest.raises(ValueError, match=error):
        bridge._report([sys.executable, "-I", "-c", code], tmp_path, "paths", [], timeout)
