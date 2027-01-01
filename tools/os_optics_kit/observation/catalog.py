"""Discoverable operations and editable starting points. No procedure runs just because it is listed."""

from __future__ import annotations

from copy import deepcopy


def _operation(source, inputs, quantities, cost, limit, *, data="columns", accuracy=None):
    return dict(source=source, inputs=inputs, quantities=quantities, cost=cost, limits=limit, data=data,
                new_trace="never" if data == "geometry" else "shared evaluation, plus excitation for derived emitters",
                accuracy=accuracy or "Check the admitted independent launches and the spatial or angular window.")


_OPERATIONS = {
    "placement": _operation(
        "geometry", "array or board frame and points_mm", "poses, corners, reflected points in mm",
        "linear in reference points", "Geometric reference only. No evidence of a hit or focus.",
        data="geometry", accuracy="Check signed normal, front, local axes and frame origin."),
    "power": _operation(
        "beam or sampled", "one registered plane", "native plane W, arrival and sample counts",
        "read one Engine plane, optional bounds can add probe work",
        "No path filter, image-quality decision or sum across planes. Uncomputed bounds leave total power open.",
        data="reading", accuracy="Use the reported value basis. Power bounds are optional."),
    "ledger": _operation(
        "beam or sampled", "power_ledger", "input, sinks and residual in W",
        "one shared trace plus Engine accounting", "Unfollowed power does not locate residual images.",
        data="ledger", accuracy="Read the Engine balance tolerance, scope and untraced terms."),
    "records": _operation(
        "sampled", "selected Engine history", "per-line totals, termination and sink counts, W, representatives",
        "aggregate at trace time, optional event storage", "No pooled count across wavelengths or monitors.",
        data="summary"),
    "flux": _operation(
        "sampled", "crossing columns", "W, crossing, sample and branch counts",
        "linear in crossings", "All crossings may count a repeated visit. Branch count requires history."),
    "paths": _operation(
        "sampled", "crossings with optional ordered physical events and surface groups",
        "class powers in W, counts, ratios, selected examples", "linear in physical interactions",
        "Unknown history stays unknown. Parity alone cannot identify an image.", data="histories"),
    "spot": _operation(
        "sampled", "crossings, optional targets or reflected launch positions",
        "centroid, bias, spread, encircled-power radii and field offsets in mm",
        "order statistics per field", "An extended footprint is not a point spread function."),
    "focus": _operation(
        "sampled", "directions, range_mm and optional offsets_mm",
        "separate axis minima and optional defocus curves in mm", "linear per requested offset",
        "Free straight continuation only. Check intervening surfaces and clipping."),
    "views": _operation(
        "sampled", "directions, optional pupils, apertures and calibrated spectral weights",
        "per-view W, coverage, leakage, optional radiometric or photometric quantities",
        "crossings times discrete views, optional quadrature",
        "Discrete views do not certify a continuum. A plane power is not luminance.",
        accuracy="Optional sampling_policy checks min_samples, min_effective_samples or "
                 "max_half_relative_difference on each view and signal without new rays."),
    "chart": _operation(
        "sampled", "finite receiver, optional pattern and launch coordinates",
        "W per pixel, optional layer maps and contrast", "crossings plus selected pixels",
        "Image-side geometric estimate. Contrast and sampling pitch do not establish MTF or measured resolution."),
}


def catalog():
    return {"schema": "os-optics-kit.observations/1", "operations": deepcopy(_OPERATIONS),
            "modes": ["minimal", "read_only"], "record": ["auto", "none", "summary", "crossings", "events"],
            "examples": ["placement", "layers", "channels", "views", "photometry", "chart", "search"],
            "scene": "Read-only interactive 3D from sampled hits. Use run --representatives N --save E.json "
                     "for examples or --record events for detailed paths (large). Export with "
                     "scene E.json [--layout RUN] --out view.html. No tracing on export.",
            "selection": "Choose checks independently. An empty list does no work. No implicit complete run."}


def example(name="layers"):
    """Return a plain, editable request. These are illustrative inputs, never device specifications."""
    from .arrays import array_example

    if name not in catalog()["examples"]:
        raise ValueError(f"unknown observation example {name!r}")
    spec = array_example("channels" if name == "channels" else "layers")
    if name == "placement":
        return {"array": spec, "checks": ["placement"]}
    request = {"array": spec, "plane": "IMG"}
    one = {"classes": ["one_each"]}
    if name == "photometry":
        from .radiometry import lambertian_source

        emitter = lambertian_source([2, 2], 1000, [{"wavelength_nm": 555, "relative_power": 1,
                                                   "efficacy_lm_W": 683}], calibration="illustrative single line")
        spec["source"].update(**emitter["source"], sample_count=4096)
        options = {"region_mm": [-1, -1, 1, 1], "photometry": emitter["photometry"],
                   "views": [{"kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": 35}],
                   "main_classes": ["one_each"], "half_sample": True}
        return {**request, "checks": [{"kind": "views", "options": options}],
                "assumptions": ["Uniform one-sided 1000 cd/m² at 555 nm with illustrative response 683 lm/W.",
                                "Geometric class and a finite receiver cone. No convergence or calibration claim."]}
    if name == "views":
        return {**request, "checks": [{"kind": "views", "options": {
            "views": [{"id": "forward", "kind": "cone", "axis": [0, 0, 1], "half_angle_deg": 60}],
            "main_classes": ["one_each"], "half_sample": True}}]}
    if name == "chart":
        spec["source"].update(size_mm=[4, 4], sample_count=8192)
        return {**request, "checks": [{"kind": "chart", "options": {
            "pattern": "vertical", "pitch_mm": 2, "size_mm": [4, 4], "shape": [12, 12], "maps": True,
            "layers": {"main": ["one_each"], "ghost": ["x_only", "y_only"], "background": ["zero", "bypass"]}}}]}
    if name == "search":
        return {"request": {**request, "checks": [
                    {"id": "collected", "kind": "flux", "select": one},
                    {"kind": "spot", "select": deepcopy(one)}, "flux"]},
                "variables": {"depth": {"path": "array.depth_mm", "unit": "mm", "values": [0.55, 0.75, 1]}},
                "metrics": {
                    "collected": {"path": "checks.collected.result.power_W", "unit": "W", "goal": "max"},
                    "width": {"path": "checks.spot.result.fields.*.target_r80_mm", "unit": "mm", "reduce": "max"},
                    "all": {"path": "checks.flux.result.power_W", "unit": "W"}},
                "budget": {"max_evaluations": 4}}
    return {**request, "checks": ["placement", "power", {"kind": "paths", "options": {"representatives": 1}},
                                    {"kind": "spot", "select": one}]}
