"""plot_results.plot_bars keeps long bar labels inside the figure, and the figure's settings to itself (offline, no
Engine run)."""

import unittest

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
