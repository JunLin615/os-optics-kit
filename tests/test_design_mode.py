"""The user's design mode (``os-optics-kit mode``): one setting for every agent host, engine-free.

Autonomous is the default; ``OS_OPTICS_DESIGN_MODE`` overrides the saved setting; an invalid value never wins and
is reported; ``set`` and ``clear`` keep keys they do not own; the Chinese labels are accepted; the skill routes to
the mode and ``team status`` reports it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

from tests.workflow_fixtures import TempDir, invoke

from os_optics_kit import cli, design_mode, mode_tool, skills


class DesignModeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.dir = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        for key in (design_mode.ENV_SETTINGS, design_mode.ENV_MODE):
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ[key])
            else:
                self.addCleanup(os.environ.pop, key, None)
        self.settings = self.dir / "nested" / "settings.json"
        os.environ[design_mode.ENV_SETTINGS] = str(self.settings)
        os.environ.pop(design_mode.ENV_MODE, None)

    def run_mode(self, *argv):
        return invoke(mode_tool.main, list(argv))

    def test_default_is_autonomous(self):
        code, report, _ = self.run_mode()
        self.assertEqual(code, 0)
        self.assertEqual((report["mode"], report["source"]), ("autonomous", "default"))
        self.assertEqual(report["label"], {"en": "Autonomous", "zh": "自主设计"})
        self.assertIn("design team", report["guidance"])
        self.assertNotIn("warnings", report)
        self.assertFalse(self.settings.exists())

    def test_set_persists_and_keeps_other_keys(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({"other": {"keep": 1}}), encoding="utf-8")
        code, report, _ = self.run_mode("set", "用户主导")
        self.assertEqual(code, 0)
        self.assertEqual((report["mode"], report["source"]), ("user-directed", "user"))
        self.assertEqual(report["label"]["zh"], "用户主导")
        self.assertIn("Do not start a team record", report["guidance"])
        stored = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(stored["design_mode"], "user-directed")
        self.assertEqual(stored["other"], {"keep": 1})
        self.assertEqual(stored["schema"], "os-optics-kit.settings")
        self.assertEqual(design_mode.current(), "user-directed")
        code, report, _ = self.run_mode("show")
        self.assertEqual(report["mode"], "user-directed")
        code, report, _ = self.run_mode("clear")
        self.assertEqual((code, report["mode"], report["source"]), (0, "autonomous", "default"))
        stored = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertNotIn("design_mode", stored)
        self.assertEqual(stored["other"], {"keep": 1})

    def test_aliases(self):
        for spelling, mode in (("autonomous", "autonomous"), ("Autonomous", "autonomous"), ("自主设计", "autonomous"),
                               ("User-Directed", "user-directed"), ("user directed", "user-directed"),
                               ("user_directed", "user-directed")):
            self.assertEqual(design_mode.normalize(spelling), mode, spelling)
        for bad in ("", "auto", "auto-mode", None, 3):
            self.assertIsNone(design_mode.normalize(bad))

    def test_env_overrides_and_invalid_values_are_reported(self):
        self.run_mode("set", "user-directed")
        os.environ[design_mode.ENV_MODE] = "autonomous"
        _, report, _ = self.run_mode()
        self.assertEqual((report["mode"], report["source"]), ("autonomous", "env"))
        self.assertIn("note", report)
        os.environ[design_mode.ENV_MODE] = "bogus"
        _, report, _ = self.run_mode()
        self.assertEqual((report["mode"], report["source"]), ("user-directed", "user"))
        self.assertTrue(any("bogus" in w for w in report["warnings"]))
        os.environ.pop(design_mode.ENV_MODE)
        self.settings.write_text(json.dumps({"design_mode": "自主设计"}), encoding="utf-8")
        _, report, _ = self.run_mode()
        self.assertEqual((report["mode"], report["source"]), ("autonomous", "user"))
        self.settings.write_text(json.dumps({"design_mode": "sideways"}), encoding="utf-8")
        _, report, _ = self.run_mode()
        self.assertEqual((report["mode"], report["source"]), ("autonomous", "default"))
        self.assertTrue(report["warnings"])

    def test_unreadable_settings_are_never_overwritten(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text("[1, 2", encoding="utf-8")
        _, report, _ = self.run_mode()
        self.assertEqual(report["mode"], "autonomous")
        self.assertTrue(report["warnings"])
        code, report, err = self.run_mode("set", "user-directed")
        self.assertEqual((code, report), (4, None))
        self.assertEqual(json.loads(err)["error"]["code"], "SETTINGS_UNREADABLE")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "[1, 2")

    def test_set_under_an_env_override_reports_what_was_saved(self):
        os.environ[design_mode.ENV_MODE] = "autonomous"
        code, report, _ = self.run_mode("set", "user-directed")
        self.assertEqual((code, report["mode"], report["source"], report["saved"]),
                         (0, "autonomous", "env", "user-directed"))
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["design_mode"], "user-directed")

    def test_set_to_the_saved_mode_writes_nothing(self):
        """Failed before: ``mode set MODE`` with MODE already saved rewrote the file (refused where it may not be
        written, as in an agent host's sandbox)."""
        self.settings.parent.mkdir(parents=True)
        text = '{"design_mode": "用户主导", "other": 1}'
        self.settings.write_text(text, encoding="utf-8")
        for spelling in ("user-directed", "用户主导"):
            code, report, _ = self.run_mode("set", spelling)
            self.assertEqual((code, report["status"], report["mode"], report["source"], report["saved"]),
                             (0, "COMPLETED", "user-directed", "user", "user-directed"), spelling)
            self.assertEqual(self.settings.read_text(encoding="utf-8"), text, "not rewritten")

    def test_set_to_the_default_with_nothing_saved_writes_nothing(self):
        """kit#213. Failed before: ``mode set autonomous`` with nothing saved wrote the settings file (refused where it
        may not be written), although the default already applied."""
        for spelling in ("autonomous", "自主设计"):
            code, report, _ = self.run_mode("set", spelling)
            self.assertEqual((code, report["mode"], report["source"]), (0, "autonomous", "default"), spelling)
            self.assertNotIn("saved", report)
            self.assertEqual(report["note"], "nothing is saved, so autonomous (the default) already applies; nothing "
                                             "was written")
            self.assertFalse(self.settings.exists())
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('{"other": 1}', encoding="utf-8")
        self.run_mode("set", "autonomous")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '{"other": 1}')
        self.settings.write_text('{"design_mode": "sideways"}', encoding="utf-8")  # an invalid value is replaced
        _, report, _ = self.run_mode("set", "autonomous")
        self.assertEqual((report["source"], report["saved"]), ("user", "autonomous"))

    def test_under_the_override_set_and_clear_say_when_the_saved_value_applies(self):
        """kit#213. Failed before: under ``OS_OPTICS_DESIGN_MODE`` set and clear wrote the file with no word that
        the override still decides and the saved value applies only once it is gone."""
        os.environ[design_mode.ENV_MODE] = "autonomous"
        tail = "the saved mode (user-directed) applies once OS_OPTICS_DESIGN_MODE is unset"
        for _ in range(2):  # a write, then the same mode already saved
            code, report, _ = self.run_mode("set", "user-directed")
            self.assertEqual((code, report["mode"], report["source"], report["saved"]),
                             (0, "autonomous", "env", "user-directed"))
            self.assertEqual(report["note"], "OS_OPTICS_DESIGN_MODE overrides the saved setting for this session; "
                                             + tail)
        code, report, _ = self.run_mode("clear")
        self.assertEqual((code, report["mode"], report["source"]), (0, "autonomous", "env"))
        self.assertTrue(report["note"].endswith("; the default (autonomous) applies once OS_OPTICS_DESIGN_MODE is "
                                                "unset"), report["note"])
        self.assertNotIn("design_mode", json.loads(self.settings.read_text(encoding="utf-8")))
        os.environ[design_mode.ENV_MODE] = "user-directed"
        _, report, _ = self.run_mode("set", "autonomous")
        self.assertTrue(report["note"].endswith("; nothing is saved, so autonomous (the default) applies once "
                                                "OS_OPTICS_DESIGN_MODE is unset; nothing was written"), report["note"])
        os.environ.pop(design_mode.ENV_MODE)
        _, report, _ = self.run_mode("show")
        self.assertNotIn("note", report)

    def test_clear_without_a_setting_writes_nothing(self):
        code, report, _ = self.run_mode("clear")
        self.assertEqual((code, report["mode"]), (0, "autonomous"))
        self.assertFalse(self.settings.exists())
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('{"other": 1}', encoding="utf-8")
        self.run_mode("clear")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '{"other": 1}')

    def test_a_directory_at_the_settings_path(self):
        self.settings.mkdir(parents=True)
        _, report, _ = self.run_mode()
        self.assertEqual(report["mode"], "autonomous")
        self.assertTrue(report["warnings"])
        code, _, err = self.run_mode("set", "user-directed")
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(err)["error"]["code"], "SETTINGS_UNREADABLE")

    def test_encodings_and_foreign_files(self):
        self.settings.parent.mkdir(parents=True)
        # a UTF-8 byte order mark is fine
        self.settings.write_bytes(b"\xef\xbb\xbf" + json.dumps({"design_mode": "用户主导"}, ensure_ascii=False).encode())
        _, report, _ = self.run_mode()
        self.assertEqual((report["mode"], report["source"]), ("user-directed", "user"))
        # another encoding is reported, never overwritten, and does not break team status
        gbk = json.dumps({"design_mode": "用户主导"}, ensure_ascii=False).encode("gbk")
        self.settings.write_bytes(gbk)
        code, report, _ = self.run_mode()
        self.assertEqual((code, report["mode"]), (0, "autonomous"))
        self.assertIn("UTF-8", report["warnings"][0])
        for args in (("set", "user-directed"), ("clear",)):
            code, _, err = self.run_mode(*args)
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SETTINGS_UNREADABLE"), args)
        self.assertEqual(self.settings.read_bytes(), gbk)
        # another tool's file, or a newer version of this one, is left unchanged
        for document in ({"schema": "other-tool", "schema_version": 3}, {"schema": "os-optics-kit.settings",
                                                                         "schema_version": 2}):
            self.settings.write_text(json.dumps(document), encoding="utf-8")
            code, _, err = self.run_mode("set", "user-directed")
            self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SETTINGS_UNREADABLE"), document)
            self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), document)

    def test_a_parent_that_is_a_file_is_refused_cleanly(self):
        blocker = self.dir / "afile"
        blocker.write_text("x", encoding="utf-8")
        os.environ[design_mode.ENV_SETTINGS] = str(blocker / "settings.json")
        code, _, err = self.run_mode("set", "user-directed")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (4, "SETTINGS_UNREADABLE"))

    def test_through_the_cli(self):
        code, report, _ = invoke(cli.main, ["mode", "set", "user-directed"])
        self.assertEqual((code, report["mode"]), (0, "user-directed"))
        code, report, _ = invoke(cli.main, ["mode"])
        self.assertEqual((code, report["mode"], report["source"]), (0, "user-directed", "user"))

    def test_refusal(self):
        code, report, err = self.run_mode("set", "manual")
        self.assertEqual((code, report), (4, None))
        self.assertEqual(json.loads(err)["error"]["code"], "ARGUMENTS_INVALID")
        self.assertFalse(self.settings.exists())

    def test_cli_and_skill_route_to_the_mode(self):
        self.assertIn("mode", cli.COMMANDS)
        skill = Path(__file__).resolve().parents[1] / skills.ENTRY_DIR
        self.assertIn("tools/mode.md", (skill / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("tools/mode.md", (skill / "workflows" / "design-team.md").read_text(encoding="utf-8"))
        self.assertTrue((skill / "tools" / "mode.md").is_file())


def test_lens_preference_is_independent(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setenv(design_mode.ENV_SETTINGS, str(path))
    monkeypatch.delenv(design_mode.ENV_LENS, raising=False)
    monkeypatch.setenv(design_mode.ENV_MODE, "autonomous")
    monkeypatch.setenv("OS_OPTICS_FAREMA", '{"team_arch":"conventional_ma","unattended":false}')

    def mode(*args):
        code, result, err = invoke(cli.main, ["mode", *args])
        assert code == 0, err
        return result

    assert mode()["lens_guidance"] == "on"
    assert not path.exists()
    path.write_text('{"design_mode":"user-directed","keep":5}', encoding="utf-8")
    old = mode()
    assert old["lens_guidance"] == "on" and old["lens_guidance_source"] == "default"
    off = mode("lens", "off")
    assert off["lens_guidance"] == "off" and off["lens_guidance_source"] == "user"
    assert "do not suggest, search or use" in off["guidance"]
    assert "one-off" in off["guidance"]
    for key in ("mode", "source", "interaction", "farema"):
        assert off[key] == old[key]
    assert json.loads(path.read_bytes())["design_mode"] == "user-directed"
    saved = path.read_bytes()
    monkeypatch.setenv(design_mode.ENV_LENS, "on")
    assert mode()["lens_guidance"] == "on" and mode()["lens_guidance_source"] == "env"
    monkeypatch.setenv(design_mode.ENV_LENS, "invalid")
    assert mode()["lens_guidance"] == "off" and mode()["warnings"]
    assert path.read_bytes() == saved
    monkeypatch.delenv(design_mode.ENV_LENS)
    assert mode("clear")["lens_guidance"] == "off"
    assert mode("set", "autonomous")["lens_guidance"] == "off"
    assert mode("lens", "on")["lens_guidance"] == "on"
    assert mode()["lens_guidance_source"] == "user"
    assert json.loads(path.read_bytes())["keep"] == 5


if __name__ == "__main__":
    unittest.main()
