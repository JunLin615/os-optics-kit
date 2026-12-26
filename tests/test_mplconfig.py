"""matplotlib gets a configuration and cache folder this process may write (``_mplconfig``), chosen before a command
imports it.

Failed before: with matplotlib's default folder missing and not creatable (a fresh user inside an agent host's
sandbox, which lets a shell write only its workspace and temporary folder), every figure command printed
matplotlib's "created a temporary cache directory" warning, built the font cache anew, and on Windows (Python
3.12.4+) failed to remove its owner-only folder at exit with a ``PermissionError`` traceback."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.workflow_fixtures import TempDir

from os_optics_kit import _mplconfig, cli

TOOLS = Path(__file__).resolve().parents[1] / "tools"
FIND_SPEC = importlib.util.find_spec  # ChooseTests replace it
HAS_MATPLOTLIB = FIND_SPEC("matplotlib") is not None


class ChooseTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        self.blocked = self.tmp / "not-a-folder"
        self.blocked.write_text("a file: no folder can be made under it", encoding="utf-8")
        self.installed = mock.patch.object(_mplconfig.util, "find_spec", lambda name: object())
        self.installed.start()
        self.addCleanup(self.installed.stop)

    def defaults(self, *folders):
        return mock.patch.object(_mplconfig, "default_folders", lambda environ=None: list(folders))

    def test_a_set_mplconfigdir_and_a_writable_default_are_left_alone(self):
        env = {"MPLCONFIGDIR": str(self.blocked / "x")}
        with self.defaults(self.blocked / "mpl"):
            self.assertIsNone(_mplconfig.prepare(env))
        self.assertEqual(env, {"MPLCONFIGDIR": str(self.blocked / "x")})
        env = {}
        with self.defaults(self.tmp / "home" / "mpl"):
            self.assertIsNone(_mplconfig.prepare(env))
        self.assertEqual(env, {})
        self.assertTrue((self.tmp / "home" / "mpl").is_dir(), "made, as matplotlib makes it")
        self.assertEqual(list((self.tmp / "home" / "mpl").iterdir()), [], "the probe file is removed")

    def test_nothing_is_done_without_matplotlib(self):
        env = {}
        with self.defaults(self.blocked / "mpl"), mock.patch.object(_mplconfig.util, "find_spec", lambda name: None):
            self.assertIsNone(_mplconfig.prepare(env))
        self.assertEqual(env, {})

    def test_a_bound_workspace_holds_the_folder(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        env = {"DSH_OSO_DESIGN_WORKSPACE": str(ws)}
        with self.defaults(self.tmp / "home" / "config", self.blocked / "cache"):
            folder = _mplconfig.prepare(env)
        self.assertEqual(folder, ws / ".os-optics" / "cache" / "matplotlib")
        self.assertEqual(env["MPLCONFIGDIR"], str(folder))
        self.assertTrue(folder.is_dir())

    def test_else_one_stable_folder_in_the_temporary_folder(self):
        temp = self.tmp / "temp"
        temp.mkdir()
        for workspace in (None, str(self.blocked), "relative/ws"):  # none, not writable, not absolute
            with self.subTest(workspace=workspace), self.defaults(self.blocked / "mpl"), \
                    mock.patch.object(tempfile, "tempdir", str(temp)):
                env = {} if workspace is None else {"DSH_OSO_DESIGN_WORKSPACE": workspace}
                first = _mplconfig.prepare(env)
                again = _mplconfig.prepare({k: v for k, v in env.items() if k != "MPLCONFIGDIR"})
                self.assertIsNotNone(first)
                self.assertEqual(first, again, "the same folder every time: the font cache is built once")
                self.assertEqual(first.parent, temp)
                self.assertTrue(first.name.startswith(_mplconfig.TEMP_PREFIX))
                self.assertEqual(env["MPLCONFIGDIR"], str(first))

    def test_no_writable_folder_sets_nothing(self):
        env = {"DSH_OSO_DESIGN_WORKSPACE": str(self.blocked)}
        with self.defaults(self.blocked / "mpl"), mock.patch.object(tempfile, "tempdir", str(self.blocked)):
            self.assertIsNone(_mplconfig.prepare(env))
        self.assertEqual(env, {"DSH_OSO_DESIGN_WORKSPACE": str(self.blocked)})

    def test_read_only_the_workspaces_font_cache_is_still_read(self):
        ws = self.tmp / "ws"
        cache = ws / ".os-optics" / "cache" / "matplotlib"
        cache.mkdir(parents=True)
        env = {"DSH_OSO_DESIGN_WORKSPACE": str(ws)}
        with self.defaults(self.blocked / "mpl"), mock.patch.object(tempfile, "tempdir", str(self.blocked)), \
                mock.patch.object(_mplconfig, "writable", lambda folder: False):
            self.assertIsNone(_mplconfig.prepare(dict(env)), "no font cache yet: nothing to read")
            (cache / "fontlist-v390.json").write_text("{}", encoding="utf-8")
            self.assertEqual(_mplconfig.prepare(env), cache)

    def cached(self, folder: Path, name: str = "fontlist-v3.11.0.json") -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("{}", encoding="utf-8")
        return folder

    def refusing(self, *folders: Path):
        """``writable`` answers False for ``folders`` (a sandbox that refuses writes there) and probes the rest."""
        real, refused = _mplconfig.writable, {folder.resolve() for folder in folders}
        return mock.patch.object(_mplconfig, "writable", lambda folder: folder not in refused and real(folder))

    def this_version(self):
        return mock.patch.object(_mplconfig, "font_cache_name", lambda: "fontlist-v3.11.0.json", create=True)

    def test_a_default_folder_holding_this_versions_font_cache_is_read_in_place(self):
        """Failed before: a user's own matplotlib folder that matplotlib accepts (``os.access`` says writable, as for
        ~/.matplotlib on Windows) but whose writes the host's sandbox refuses moved the cache into the workspace,
        built it there anew (seconds, ~180 KB) and made ``.os-optics/cache`` for every command."""
        home = self.cached(self.tmp / "home" / "mpl")
        ws = self.tmp / "ws"
        ws.mkdir()
        env = {"DSH_OSO_DESIGN_WORKSPACE": str(ws)}
        with self.defaults(home), self.refusing(home), self.this_version():
            self.assertIsNone(_mplconfig.prepare(env))
        self.assertEqual(env, {"DSH_OSO_DESIGN_WORKSPACE": str(ws)})
        self.assertEqual(list(ws.iterdir()), [], "nothing made in the workspace")

    def test_only_this_versions_cache_in_folders_matplotlib_accepts_is_read_in_place(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        chosen = ws / ".os-optics" / "cache" / "matplotlib"
        config, cache = self.tmp / "home" / "config", self.tmp / "home" / "cache"
        config.mkdir(parents=True)
        cases = (("another version's cache", self.cached(self.tmp / "old", "fontlist-v390.json"), None),
                 ("a cache in the configuration folder, not the cache folder", self.cached(config), cache),
                 ("a folder matplotlib refuses (os.access)", self.cached(self.tmp / "denied"), None))
        for label, first, second in cases:
            folders = [first] if second is None else [first, second]
            access = (lambda path, mode: False) if "os.access" in label else os.access
            with self.subTest(label), self.defaults(*folders), self.refusing(*folders), self.this_version(), \
                    mock.patch.object(_mplconfig.os, "access", access):
                self.assertEqual(_mplconfig.prepare({"DSH_OSO_DESIGN_WORKSPACE": str(ws)}), chosen)

    def test_the_workspace_folder_is_probed_without_being_made(self):
        """Failed before: the probe made ``<workspace>/.os-optics/cache/matplotlib`` even when it was not chosen."""
        ws = self.tmp / "ws"
        ws.mkdir()
        folder = ws / ".os-optics" / "cache" / "matplotlib"
        self.assertTrue(_mplconfig.could_make(folder, ws))
        self.assertEqual(list(ws.iterdir()), [], "nothing made, the probe file removed")
        (ws / ".os-optics").write_text("a file: no folder can be made under it", encoding="utf-8")
        self.assertFalse(_mplconfig.could_make(folder, ws))
        self.assertFalse(_mplconfig.could_make(self.tmp / "no-ws" / ".os-optics", self.tmp / "no-ws"),
                         "a workspace that does not exist is not made")

    def test_the_font_cache_name_without_importing_matplotlib(self):
        with mock.patch.object(_mplconfig.util, "find_spec", lambda name: None):
            self.assertIsNone(_mplconfig.font_cache_name())
        if HAS_MATPLOTLIB:
            from matplotlib import font_manager

            with mock.patch.object(_mplconfig.util, "find_spec", FIND_SPEC):
                self.assertEqual(_mplconfig.font_cache_name(), f"fontlist-v{font_manager.FontManager.__version__}.json")

    @unittest.skipIf(os.name == "nt", "POSIX owners")
    def test_a_temporary_folder_others_may_write_is_not_used(self):
        temp = self.tmp / "temp"
        (temp / f"{_mplconfig.TEMP_PREFIX}{os.getuid()}").mkdir(parents=True, mode=0o777)
        os.chmod(temp / f"{_mplconfig.TEMP_PREFIX}{os.getuid()}", 0o777)
        with self.defaults(self.blocked / "mpl"), mock.patch.object(tempfile, "tempdir", str(temp)):
            self.assertIsNone(_mplconfig.prepare({}))


class DefaultFolderTests(unittest.TestCase):
    def test_matplotlibs_own_defaults(self):
        home = Path.home()
        self.assertEqual(_mplconfig.default_folders({}, "linux"),
                         [home / ".config" / "matplotlib", home / ".cache" / "matplotlib"])
        self.assertEqual(_mplconfig.default_folders({"XDG_CONFIG_HOME": "/c", "XDG_CACHE_HOME": "/k"}, "linux"),
                         [Path("/c", "matplotlib"), Path("/k", "matplotlib")])
        self.assertEqual(_mplconfig.default_folders({}, "darwin"), [home / ".matplotlib"])
        with mock.patch.object(Path, "is_dir", lambda self: False):
            self.assertEqual(_mplconfig.default_folders({"LOCALAPPDATA": "L"}, "win32", (3, 11)),
                             [Path("L", "matplotlib")])
            self.assertEqual(_mplconfig.default_folders({"LOCALAPPDATA": "L"}, "win32", (3, 10)),
                             [home / ".matplotlib"])
        with mock.patch.object(Path, "is_dir", lambda self: True):  # an existing ~/.matplotlib is kept
            self.assertEqual(_mplconfig.default_folders({"LOCALAPPDATA": "L"}, "win32", (3, 11)),
                             [home / ".matplotlib"])


def _imports(path: Path, module: str) -> tuple[set[str], bool]:
    """The Kit modules ``module`` (at ``path``) imports anywhere in its code (also inside functions), and whether it
    imports matplotlib itself."""
    import ast

    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    names: set[str] = set()
    matplotlib = False
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                matplotlib |= alias.name.split(".")[0] == "matplotlib"
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")[:len(package.split(".")) - node.level + 1]
                origin = ".".join(base + ([node.module] if node.module else []))
            else:
                origin = node.module or ""
                matplotlib |= origin.split(".")[0] == "matplotlib"
            names.add(origin)
            names.update(f"{origin}.{alias.name}" for alias in node.names)
    return names, matplotlib


def _module_paths() -> dict[str, Path]:
    root = TOOLS / "os_optics_kit"
    out = {}
    for path in root.rglob("*.py"):
        parts = path.relative_to(TOOLS).with_suffix("").parts
        out[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return out


#: Modules that draw but that each Kit module importing them imports only after its own ``_mplconfig.prepare()``
#: (``prepares_before_importing`` checks it): a command reaching matplotlib only through them prepares where it draws,
#: so it is not in ``cli.MATPLOTLIB_COMMANDS`` (kit#213: ``export`` draws only for ``manufacturing --pdf``).
PREPARED_WHERE_IMPORTED = {"os_optics_kit.export_pdf": "os_optics_kit.export_manufacturing"}


def prepares_before_importing(path: Path, target: str) -> bool:
    """Whether the module at ``path`` imports ``target`` at least once, and every import of it (``from . import
    name``, ``from PACKAGE import name``, ``from .name import ...``, ``import PACKAGE.name``) is inside a function,
    after a ``_mplconfig.prepare()`` statement that runs whenever the import does: one earlier in the same block or
    in a block around it. A ``prepare()`` inside an ``if``, a loop, a ``try`` or a nested function does not prepare
    what comes after that statement (kit#358); a nested function starts unprepared."""
    import ast

    package, _, name = target.rpartition(".")

    def imports(node) -> bool:
        if isinstance(node, ast.Import):
            return any(alias.name == target or alias.name.startswith(target + ".") for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:  # relative to the package of ``path`` (the Kit's modules sit in one package)
                return module == name or (not module and any(alias.name == name for alias in node.names))
            return module == target or (module == package and any(alias.name == name for alias in node.names))
        return False

    def prepares(node) -> bool:
        call = node.value if isinstance(node, ast.Expr) else None
        return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "prepare"
                and isinstance(call.func.value, ast.Name) and call.func.value.id == "_mplconfig")

    found, unprepared = [], []

    def block(statements, prepared: bool, in_function: bool) -> None:
        for node in statements:
            if prepares(node):
                prepared = True
            elif imports(node):
                found.append(node)
                if not (prepared and in_function):
                    unprepared.append(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                block(node.body, False, True)
            elif isinstance(node, ast.ClassDef):
                block(node.body, False, in_function)
            else:
                for field in ("body", "orelse", "finalbody", "handlers", "cases"):
                    for inner in getattr(node, field, None) or ():
                        block(inner.body if isinstance(inner, (ast.ExceptHandler, ast.match_case)) else [inner],
                              prepared, in_function)

    block(ast.parse(path.read_text(encoding="utf-8")).body, False, False)
    return bool(found) and not unprepared


def matplotlib_commands() -> set[str]:
    """The commands whose module imports matplotlib, itself or through the Kit modules it imports. ``_engine`` is left
    out: its ``require_matplotlib`` only checks the plot extra for a command that draws; so are the modules of
    ``PREPARED_WHERE_IMPORTED``, whose importers prepare first."""
    graph = {name: _imports(path, name) for name, path in _module_paths().items()}
    graph["os_optics_kit._engine"] = (graph["os_optics_kit._engine"][0], False)
    for module in PREPARED_WHERE_IMPORTED:
        graph[module] = (graph[module][0], False)

    def draws(name: str, seen: set[str]) -> bool:
        if name in seen:
            return False
        seen.add(name)
        names, matplotlib = graph[name]
        return matplotlib or any(draws(other, seen) for other in names if other in graph)

    return {command for command, (module, _) in cli.COMMANDS.items() if draws(f"os_optics_kit.{module}", set())}


class PreparedWhereImportedTests(unittest.TestCase):
    def test_what_prepares_before_importing_accepts(self):
        """kit#358: an import in a nested block or a nested function, at module level, or after a conditional
        ``prepare()`` is unprepared, also beside a prepared one. Before, the check saw only the imports among a
        function's own statements and any ``prepare()`` call inside them: it answered True for each of the
        unprepared ones below (beside the prepared import), and False for the prepared ``from .export_pdf import``,
        ``from os_optics_kit.export_pdf import`` and the import prepared around its block."""
        good = "def ok():\n    from . import _mplconfig\n    _mplconfig.prepare()\n    from . import export_pdf\n"
        prepared = "def f():\n    _mplconfig.prepare()\n"
        for source, expected in (
                (good, True),
                (prepared + "    if x:\n        from . import export_pdf\n", True),  # prepared around its block
                (prepared + "    from os_optics_kit.export_pdf import pdf_bytes\n", True),
                (prepared + "    from .export_pdf import pdf_bytes\n", True),
                (prepared + "    with x:\n        import os_optics_kit.export_pdf\n", True),
                ("def f():\n    from . import export_pdf\n", False),
                ("def f():\n    if x:\n        from . import export_pdf\n", False),
                ("def f():\n    for x in y:\n        from .export_pdf import pdf_bytes\n", False),
                ("def f():\n    if x:\n        _mplconfig.prepare()\n    from . import export_pdf\n", False),
                ("def f():\n    try:\n        _mplconfig.prepare()\n    except OSError:\n        pass\n"
                 "    from . import export_pdf\n", False),
                (prepared + "    def g():\n        from . import export_pdf\n", False),
                ("import os_optics_kit.export_pdf\n", False),
                ("_mplconfig.prepare()\nfrom os_optics_kit import export_pdf\n", False),  # module level
                ("def f():\n    pass\n", False)):  # no import at all
            for beside in ("", good):  # alone, and beside a prepared import
                if source == good and beside:
                    continue
                with self.subTest(source, beside=bool(beside)), tempfile.TemporaryDirectory() as folder:
                    module = Path(folder) / "m.py"
                    module.write_text(beside + source, encoding="utf-8")
                    self.assertIs(prepares_before_importing(module, "os_optics_kit.export_pdf"),
                                  expected or (bool(beside) and source == "def f():\n    pass\n"))

    def test_the_listed_modules_are_imported_only_after_prepare(self):
        """Each module of ``PREPARED_WHERE_IMPORTED`` is imported by its listed importer only, after ``prepare``."""
        for module, importer in PREPARED_WHERE_IMPORTED.items():
            path = TOOLS.joinpath(*importer.split(".")).with_suffix(".py")
            self.assertTrue(prepares_before_importing(path, module), f"{importer} imports {module} before prepare")
            importers = {name for name, path in _module_paths().items() if module in _imports(path, name)[0]}
            self.assertEqual(importers, {importer})

    def test_manufacturing_pdf_prepares_before_it_draws(self):
        from os_optics_kit import export_manufacturing

        calls = []
        with mock.patch.object(_mplconfig, "prepare", lambda: calls.append("prepare")):
            module = export_manufacturing._pdf_module()
        self.assertEqual((calls, module.__name__), (["prepare"], "os_optics_kit.export_pdf"))


class CliTests(unittest.TestCase):
    def order(self, argv):
        order = []
        real = cli.importlib.import_module

        def imported(name, package=None):
            if package == "os_optics_kit":
                order.append(name)
            return real(name, package)

        with mock.patch.object(_mplconfig, "prepare", lambda: order.append("prepare")), \
                mock.patch.object(cli.importlib, "import_module", imported), mock.patch("sys.stdout"):
            cli.main(argv)
        return order

    def test_a_figure_command_prepares_before_its_module_is_imported(self):
        self.assertEqual(self.order(["plot", "--help"])[:2], ["prepare", ".plot_results"])

    def test_only_the_commands_that_import_matplotlib_prepare(self):
        """kit#213. Failed before: every command ran ``prepare``, so where no default matplotlib folder could be made
        a host-bound ``mode show`` or ``requirement list`` made ``<workspace>/.os-optics/cache/matplotlib``."""
        self.assertEqual(set(cli.MATPLOTLIB_COMMANDS), matplotlib_commands())
        for argv in (["mode", "show"], ["skills", "list"], ["fans", "--help"], ["export", "zmx", "--help"],
                     ["export", "tolerance-report", "--help"]):
            with self.subTest(argv[0]):
                self.assertNotIn("prepare", self.order(argv))

    @unittest.skipUnless(HAS_MATPLOTLIB, "needs matplotlib")
    def test_a_bound_workspace_gets_no_matplotlib_folder_from_other_commands(self):
        with TempDir() as tmp:
            blocked = tmp / "not-a-folder"
            blocked.write_text("x", encoding="utf-8")
            ws = tmp / "ws"
            ws.mkdir()
            env = {"DSH_OSO_DESIGN_WORKSPACE": str(ws), "OS_OPTICS_USER_SETTINGS": str(tmp / "settings.json")}
            with mock.patch.dict(os.environ, env), mock.patch.object(_mplconfig, "default_folders",
                                                                     lambda environ=None: [blocked / "mpl"]), \
                    mock.patch("sys.stdout"):
                os.environ.pop(_mplconfig.ENV, None)
                cli.main(["mode", "show"])
                self.assertFalse((ws / ".os-optics").exists())
                cli.main(["plot", "--help"])
                self.assertTrue((ws / ".os-optics" / "cache" / "matplotlib").is_dir())

    @unittest.skipUnless(HAS_MATPLOTLIB, "needs matplotlib")
    def test_a_fresh_user_whose_default_folder_cannot_be_made(self):
        """A real process: the home folder is a file, so matplotlib's default folder cannot be made; a command runs,
        then matplotlib is imported: no warning, the folder is the Kit's, and it is used again the next time."""
        with TempDir() as tmp:
            home = tmp / "home-is-a-file"
            home.write_text("x", encoding="utf-8")
            temp = tmp / "temp"
            temp.mkdir()
            env = {k: v for k, v in os.environ.items()
                   if k not in ("MPLCONFIGDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "DSH_OSO_DESIGN_WORKSPACE")}
            env.update({"HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "local"),
                        "TMP": str(temp), "TEMP": str(temp), "TMPDIR": str(temp), "PYTHONPATH": str(TOOLS),
                        "MPLBACKEND": "Agg", "OS_OPTICS_USER_SETTINGS": str(tmp / "settings.json")})
            script = ("import contextlib, io, os\n"
                      "from os_optics_kit import cli\n"
                      "with contextlib.redirect_stdout(io.StringIO()):\n"
                      "    cli.main(['plot', '--help'])\n"
                      "import matplotlib, matplotlib.font_manager\n"
                      "print(matplotlib.get_cachedir())\n")
            runs = [subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                                   timeout=300) for _ in range(2)]
            for run in runs:
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertNotIn("temporary cache directory", run.stderr)
                self.assertNotIn("Traceback", run.stderr)
                self.assertEqual(Path(run.stdout.strip()).parent, temp)
            self.assertEqual(runs[0].stdout, runs[1].stdout)
            self.assertTrue(list(Path(runs[0].stdout.strip()).glob("fontlist-*.json")), "the font cache is kept")
            self.assertEqual([p.name for p in temp.iterdir()], [Path(runs[0].stdout.strip()).name],
                             "no matplotlib-* folder is left behind")


if __name__ == "__main__":
    unittest.main()
