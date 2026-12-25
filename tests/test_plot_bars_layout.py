"""plot_results.plot_bars keeps long bar labels inside the figure, and the figure's settings to itself (offline, no
Engine run)."""

import unittest
import warnings

from tests.workflow_fixtures import TempDir, quiet_environment, requires_matplotlib

quiet_environment()

from os_optics_kit import plot_results as pr  # noqa: E402


@requires_matplotlib
class PlotBarsLayoutTests(unittest.TestCase):
    def test_long_labels_stay_inside_the_figure(self):
        captured = []
        original = pr.save

        def capture(fig, out_dir, name, text):
            captured.append(fig)
            return original(fig, out_dir, name, text)

        pr.save = capture
        try:
            with TempDir() as tmp:
                pr.plot_bars(["a_rather_long_parameter_name\nscale 0.05 mm", "short"], [1.0, -0.5], "mm", tmp, "bars",
                             title="labels")
        finally:
            pr.save = original
        fig = captured[0]
        # A saved/closed figure can have the base canvas after an SVG export.
        # Render the final layout explicitly before checking its label bounds.
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        canvas = FigureCanvasAgg(fig)
        canvas.draw()
        renderer = canvas.get_renderer()
        for label in fig.axes[0].get_yticklabels():
            self.assertGreaterEqual(label.get_window_extent(renderer).x0, 0.0)

    def test_chinese_names_and_folders_are_drawn(self):
        """matplotlib drew empty boxes for them and warned about every glyph."""
        from os_optics_kit import presentation

        if not presentation.cjk_families():
            self.skipTest("needs an installed Chinese font")
        with TempDir() as tmp, warnings.catch_warnings():
            warnings.simplefilter("error")
            source = tmp / "运行 一" / "data.json"
            source.parent.mkdir()
            source.write_text("{}", encoding="utf-8")
            pr.plot_bars(["透镜位置", "short"], [1.0, -0.5], "mm", tmp / "图表", "bars", title="灵敏度", source=source)
            self.assertIn("运行 一", (tmp / "图表" / "bars.svg").read_text(encoding="utf-8"))

    def test_a_figure_leaves_the_settings_of_the_process(self):
        import matplotlib

        matplotlib.use("Agg")  # the kit draws files only: the backend stays selected
        with TempDir() as tmp, matplotlib.rc_context({"font.size": 17.0, "axes.grid": False, "svg.fonttype": "path"}):
            before = dict(matplotlib.rcParams)
            pr.plot_bars(["a", "b"], [1.0, -0.5], "mm", tmp, "bars", title="settings")
            after = dict(matplotlib.rcParams)
        self.assertEqual({key: after[key] for key in after if after[key] != before[key]}, {})


if __name__ == "__main__":
    unittest.main()
