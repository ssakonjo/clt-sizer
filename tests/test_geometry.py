import pytest

from clt_sizer.cases import Case
from clt_sizer.config import Config
from clt_sizer.geometry import (build_case_geometry, order_surface_lines,
                                polygon_area, surface_polygon)


def sized(short=3.0, long=4.5, bp=300, plies=7, fire=60):
    return Case(id="1.1", short_m=short, long_m=long, sdl_kpa=2.5, live_kpa=1.9,
                fire_min=fire, baseplate_mm=bp, plies=plies)


@pytest.mark.parametrize("short,long,bp,plies,fire", [
    (3.0, 4.5, 200, 7, 120), (3.5, 4.5, 400, 5, 60), (3.0, 3.0, 250, 9, 40),
    (3.0, 4.5, 350, 7, 0),
])
def test_surfaces_close_and_tile_both_panels(short, long, bp, plies, fire):
    geom = build_case_geometry(sized(short, long, bp, plies, fire), Config())
    assert geom.L == pytest.approx(2 * long) and geom.B == pytest.approx(short)
    assert len(geom.surfaces) == 14
    for panel in (geom.ambient_surfaces, geom.fire_surfaces):
        areas = [polygon_area(surface_polygon(geom, geom.surfaces[n - 1])) for n in panel]
        # four quarter plates + two half plates = 2 full plates
        plate = (bp / 1000) ** 2
        assert sum(areas[:6]) == pytest.approx(2 * plate)
        assert sum(areas) == pytest.approx(geom.L * geom.B)


def test_numbering_and_thickness_assignment():
    geom = build_case_geometry(sized(plies=7, fire=60), Config())
    assert geom.ambient_surfaces == list(range(1, 8))
    assert geom.fire_surfaces == list(range(8, 15))
    assert {s["thickness"] for s in geom.surfaces[:7]} == {2}
    assert {s["thickness"] for s in geom.surfaces[7:]} == {7}
    assert [s["support"] for s in geom.surfaces[:7]] == [1] * 6 + [None]
    n = len(geom.nodes) // 2
    # fire panel is an exact copy shifted by B + gap in +Y
    for (x1, y1), (x2, y2) in zip(geom.nodes[:n], geom.nodes[n:]):
        assert x1 == pytest.approx(x2)
        assert y2 - y1 == pytest.approx(3.0 + 6.0)


def test_no_fire_uses_ambient_thickness_on_both_panels():
    geom = build_case_geometry(sized(plies=9, fire=0), Config())
    assert {s["thickness"] for s in geom.surfaces} == {3}


def test_short_double_span_option():
    config = Config()
    config.geometry.double_span_direction = "short"
    geom = build_case_geometry(sized(), config)
    assert (geom.L, geom.B) == (6.0, 4.5)


@pytest.mark.parametrize("case,message", [
    (sized(plies=3), "3-ply"),
    (sized(plies=5, fire=120), "120 min"),
    (sized(bp=None), "no baseplate"),
    (sized(bp=3000), "does not fit"),
])
def test_invalid_cases_fail_locally(case, message):
    with pytest.raises(ValueError, match=message):
        build_case_geometry(case, Config())


def test_order_surface_lines_rejects_open_boundary():
    lines = [(1, 2), (2, 3), (3, 4)]
    with pytest.raises(ValueError):
        order_surface_lines([1, 2, 3], lines)
