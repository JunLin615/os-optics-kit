"""Native Project checks for the attributed Network 19 examples in tests/fixtures."""

from decimal import Decimal
from pathlib import Path

import pytest

from tests.workflow_fixtures import requires_engine

EXAMPLES = Path(__file__).parent / "fixtures" / "generative_optical_design"
D_LINE = 587.5618


def _import_and_run(name, efl, bfl, **options):
    from os_optics.local import evaluate_project, json_api, load_project, paraxial_analysis
    from os_optics_kit.prescription_generative import generative_project

    report = {}
    project = generative_project(EXAMPLES / name, report, **options)
    payload = project.payload()
    checked = json_api.check_project(payload)
    assert checked["ok"], checked.get("error")
    native = load_project(payload)
    result = evaluate_project(native, outputs=("readings",)).result
    assert result.outcome.execution.complete
    assert {(a.beam.source_id, a.beam.wavelength_nm) for a in result.observations[0].arrivals} == {
        (field, line) for field in ("SRC1", "SRC2") for line in (486.1327, D_LINE, 656.2725)
    }

    # Measure the compiled lenses independently of the adapter's first-order calculation.
    lenses = [c.instance_id for c in native.components if c.optical_role == "lens"]
    system = paraxial_analysis(native, {"components": lenses, "wavelength_nm": D_LINE})["system"]
    for key, expected in (("efl_mm", efl), ("bfl_mm", bfl)):
        assert system[key] == pytest.approx(expected, abs=1e-5)
        assert report["generative"]["focus"][key] == pytest.approx(expected, abs=1e-5)
    image, = native.observations
    assert image.pose.position_mm[2] == pytest.approx(system["rear_focal_point_mm"][2], abs=1e-7)
    return native


def _check_ray(project, ray, stop_y, image_y):
    # Meridional heights computed separately from the JSON using spherical sag
    # and Snell's law, with the observation at the d-line paraxial focus.
    stop = next(s for s in ray["paths"][0]["segments"]
                if s["end_surface_id"] == project.system_aperture.stop_surface_id)
    assert stop["end_mm"][1] == pytest.approx(stop_y, abs=1e-7)
    hit, = ray["observations"]
    assert hit["counted"]
    assert hit["v_mm"] == pytest.approx(image_y, abs=1e-7)


@requires_engine
@pytest.mark.parametrize(("options", "efl", "bfl"), [
    ({}, 90.000172955, 25.015936075),
    ({"scale": 0.99999807828207}, 90.0, 25.015888001354),
])
def test_internal_stop_triplet(options, efl, bfl):
    from os_optics.local import trace_system_pupil
    from os_optics.prescription import extract_surface_table

    project = _import_and_run("07_90mm_f1.8_6el.json", efl, bfl, stop_radius_mm=15.02671575, **options)
    scale = options.get("scale", 1)
    table, _ = extract_surface_table(project.payload())
    assert table.stop_index == 6
    assert len(table.surfaces) == 11
    triplet = table.surfaces[2:6]
    assert len({s.element for s in triplet}) == 1
    assert [s.material for s in triplet[:3]] == ["N-FK51A", "SF6", "N-LAF36"]
    factor = Decimal(str(scale))
    for joint, radius, clear in zip(triplet[1:3], ("-112.6484", "-11877.5719"), ("22.02", "18.92"), strict=True):
        assert joint.radius_mm == Decimal(radius) * factor
        assert joint.clear_semi_diameter_mm == Decimal(clear) * factor
    sf6 = table.materials_by_id["SF6"].definition["dispersion"]
    assert tuple(map(Decimal, sf6["refractive_index"])) == tuple(map(Decimal, (
        "1.827752113880699", "1.805182", "1.7960919378228395",
    )))
    # A 25 mm axial launch just clears the physical iris at d. A unit
    # normalized ray would clip because the entrance pupil is paraxial.
    radius = 26.606878513347
    rim = 25 / radius
    trace = trace_system_pupil(project, source_id="SRC1", wavelength_nm=D_LINE,
                              pupil_coordinates=[(0, 0), (0, rim), (0, -rim), (0, 1)])
    assert trace["entrance_pupil_radius_mm"] == pytest.approx(radius * scale, abs=1e-7)
    axis, upper, lower, clipped = trace["rays"]
    _check_ray(project, axis, 0, 0)
    for ray, sign in ((upper, 1), (lower, -1)):
        _check_ray(project, ray, sign * scale * 15.026711099, sign * scale * 0.008466050)
    assert not clipped["observations"]

    # The launch offset was found by bisecting stop height at 13.5138
    # degrees. The paraxial pupil center misses the stop center by 0.23 mm.
    chief, = trace_system_pupil(project, source_id="SRC2", wavelength_nm=D_LINE,
                                pupil_coordinates=[(0, -0.373573236085 / radius)])["rays"]
    _check_ray(project, chief, 0, 21.701018996 * scale)


@requires_engine
def test_front_stop_doublets():
    from os_optics.local import trace_system_pupil

    project = _import_and_run("06_60mm_f2.8_7el.json", 59.999808284, 27.084963434)
    # The front stop coincides with the pupil. The default estimate
    # uses the measured d-line focal length and the stated f-number.
    axial = trace_system_pupil(project, source_id="SRC1", pupil_coordinates=[(0, 10 / 10.714251661824)])
    images = {486.1327: 0.051723541, D_LINE: 0.034125585, 656.2725: 0.041557741}
    assert {ray["wavelength_nm"] for ray in axial["rays"]} == images.keys()
    for ray in axial["rays"]:
        _check_ray(project, ray, 10, images[ray["wavelength_nm"]])
    chief, = trace_system_pupil(project, source_id="SRC2", wavelength_nm=D_LINE,
                                pupil_coordinates=[(0, 0)])["rays"]
    _check_ray(project, chief, 0, 21.422516954)
