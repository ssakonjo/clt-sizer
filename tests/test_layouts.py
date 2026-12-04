"""Single-span panels and double spans with the middle columns off centre."""

import math

import pandas as pd
import pytest

from clt_sizer.cases import (Case, case_from_mapping, generate_cases, parse_span,
                             read_cases_csv, write_cases_csv)
from clt_sizer.config import Config
from clt_sizer.excel_io import results_rows
from clt_sizer.geometry import (build_case_geometry, order_surface_lines, polygon_area,
                                surface_polygon)
from clt_sizer.results import apply_tables, check_case
from clt_sizer.sizing import size_case
from test_sizing import FakeSheet


def sized(layout="double", span2=None, fire=60, **kw):
    return Case("9.1", 3.0, 4.5, 2.5, 1.9, fire, layout=layout, span2_m=span2,
                baseplate_mm=300, plies=7, vp_util=0.5, vp_fire_util=0.5, rating="E1",
                mr_x=145.9, mr_y=24.2, mr_x_fire=98.3, mr_y_fire=17.8, **kw)


def column_positions(geom, surfaces):
    """Centre of every supported plate in the given panel."""
    out = []
    for s in geom.surfaces:
        if s["no"] in surfaces and s["support"] is not None:
            pts = surface_polygon(geom, s)
            out.append(round(sum(p[0] for p in pts) / len(pts), 6))
    return out


def ambient_area(geom):
    return sum(polygon_area(surface_polygon(geom, s)) for s in geom.surfaces
               if s["no"] in geom.ambient_surfaces)


def test_single_span_has_four_corner_plates_and_one_main_surface():
    geom = build_case_geometry(sized("single"), Config())
    assert geom.spans == [4.5] and geom.L == 4.5
    assert len(geom.ambient_surfaces) == 5 and len(geom.fire_surfaces) == 5
    assert sorted(column_positions(geom, geom.ambient_surfaces)) == pytest.approx(
        [0.075, 0.075, 4.425, 4.425])        # quarter plates' centroids at the corners
    assert ambient_area(geom) == pytest.approx(4.5 * 3.0)
    assert geom.bay_surfaces == [[5]]
    for s in geom.surfaces:
        order_surface_lines(s["boundary_lines"], geom.lines)


def test_unequal_double_span_moves_middle_columns_and_splits_bays():
    geom = build_case_geometry(sized(span2=3.0), Config())
    assert geom.spans == [4.5, 3.0] and geom.L == 7.5
    middle = [x for x in column_positions(geom, geom.ambient_surfaces) if 1 < x < 7]
    assert middle == pytest.approx([4.5, 4.5])     # half plates centred on x = l1
    assert len(geom.ambient_surfaces) == 8           # 6 plates + 2 bays
    assert geom.bay_surfaces == [[7], [8]]
    bay1, bay2 = (polygon_area(surface_polygon(geom, geom.surfaces[n - 1])) for n in (7, 8))
    plates = 4 * 0.15 ** 2 + 2 * 2 * 0.15 ** 2      # 4 quarter + 2 half plates
    assert bay1 + bay2 + plates == pytest.approx(7.5 * 3.0)
    assert bay1 > bay2
    assert ambient_area(geom) == pytest.approx(7.5 * 3.0)
    # fire panel mirrors the split
    assert len(geom.fire_surfaces) == 8


def test_equal_bays_given_explicitly_keep_the_original_model():
    a = build_case_geometry(sized(), Config())
    b = build_case_geometry(sized(span2=4.5), Config())
    assert (a.nodes, a.lines, a.surfaces) == (b.nodes, b.lines, b.surfaces)
    assert len(a.ambient_surfaces) == 7 and a.bay_surfaces == [[7], [7]]


def test_baseplate_must_fit_the_shorter_bay():
    with pytest.raises(ValueError, match="does not fit a 0.25 x 3 m bay"):
        build_case_geometry(sized(span2=0.25), Config())


def _defl_tables(geom, bay_mm):
    """u_z per ambient surface: each bay's own deflection, plates ~0."""
    def table(scale):
        values = []
        for s in geom.ambient_surfaces + geom.fire_surfaces:
            value = 0.0
            for bay, mm in zip(geom.bay_surfaces, bay_mm):
                if s in bay:
                    value = -mm / 1000 * scale
            values.append(value)
        return pd.DataFrame({"surface_no": geom.ambient_surfaces + geom.fire_surfaces,
                             "u_z": values})
    moments = pd.DataFrame({"surface_no": geom.ambient_surfaces + geom.fire_surfaces,
                            "m_x": -1000.0, "m_y": 500.0})
    return {1: moments, 2: moments, 3: table(1.0), 4: table(1.2)}


def test_per_bay_deflection_read_and_worst_bay_governs():
    case = sized(span2=3.0)
    geom = build_case_geometry(case, Config())
    apply_tables(case, _defl_tables(geom, [6.0, 9.0]), geom, Config())
    assert (case.defl_long_term_mm, case.defl_long_term_2_mm) == (6.0, 9.0)
    assert case.defl_creep_2_mm == pytest.approx(10.8)
    res = check_case(case, Config())
    d1, d2 = math.hypot(4.5, 3) * 1000, math.hypot(3, 3) * 1000
    assert res.long_term_ratio == pytest.approx(min(d1 / 6.0, d2 / 9.0))
    assert res.long_term_ratio == pytest.approx(d2 / 9.0)     # short bay governs here


def test_equal_bays_fill_one_deflection_and_use_the_bay_diagonal():
    case = sized()
    geom = build_case_geometry(case, Config())
    apply_tables(case, _defl_tables(geom, [5.0, 5.0]), geom, Config())
    assert case.defl_long_term_mm == 5.0 and case.defl_long_term_2_mm is None
    res = check_case(case, Config())
    assert res.long_term_ratio == pytest.approx(math.hypot(3, 4.5) * 1000 / 5.0)


def test_single_span_deflection_uses_panel_diagonal():
    case = sized("single", defl_long_term_mm=10.0, defl_creep_mm=12.0)
    res = check_case(case, Config())
    assert res.creep_ratio == pytest.approx(math.hypot(3, 4.5) * 1000 / 12.0)


def test_parse_span_and_generator_layouts():
    assert parse_span("3x4.5") == (3.0, 4.5)
    assert parse_span(" 3X4.5+3.5 ") == (3.0, 4.5, 3.5)
    with pytest.raises(ValueError):
        parse_span("3x4+4+4")
    cases = generate_cases([(3, 4.5), (3, 4.5, 3.5)], [2.5], [1.9, 4.8], [0],
                           ["double", "single"])
    # double: 2 spans x 2 loads; single: unequal span skipped -> 1 x 2
    assert [(c.id, c.layout, c.span2_m) for c in cases] == [
        ("1.1", "double", None), ("1.2", "double", None),
        ("2.1", "double", 3.5), ("2.2", "double", 3.5),
        ("3.1", "single", None), ("3.2", "single", None)]


def test_layout_round_trips_through_csv_and_defaults_to_double(tmp_path):
    path = tmp_path / "c.csv"
    write_cases_csv([sized("single"), sized(span2=3.0)], path)
    back = read_cases_csv(path)
    assert [(c.layout, c.span2_m) for c in back] == [("single", None), ("double", 3.0)]
    legacy = case_from_mapping({"id": 1, "short_m": 3, "long_m": 4.5, "sdl_kpa": 2,
                                "live_kpa": 2, "layout": float("nan")})
    assert legacy.layout == "double"
    with pytest.raises(ValueError, match="layout"):
        case_from_mapping({"id": 1, "short_m": 3, "long_m": 4.5, "sdl_kpa": 2,
                           "live_kpa": 2, "layout": "triple"})


def test_report_has_layout_and_bay_columns():
    case = sized(span2=3.0, defl_long_term_mm=6.0, defl_long_term_2_mm=9.0)
    header, rows = results_rows([case], [check_case(case, Config())])
    row = dict(zip(header, rows[0]))
    assert row["Layout"] == "double" and row["Bay 2 (m)"] == 3.0
    assert row["Bay 2 long-term defl (mm)"] == 9.0


def test_excel_sizing_sends_second_bay_and_rejects_single_span():
    sheet = FakeSheet()
    case = Case("1", 3, 4.5, 2.5, 1.9, 60, span2_m=3.5)
    size_case(sheet, case, Config())
    assert sheet.cells["C44"] == 4.5 and sheet.cells["C46"] == 3.5
    with pytest.raises(ValueError, match="single spans"):
        size_case(FakeSheet(), Case("2", 3, 4.5, 2.5, 1.9, 0,
                                                     layout="single"), Config())


def test_cli_generate_unequal_and_single(tmp_path):
    from clt_sizer.cli import main

    out = tmp_path / "c.csv"
    assert main(["generate", "--span", "3x4.5+3.5", "3x4.5", "--sdl", "2.5", "--live", "1.9",
                 "--layout", "double", "single", "-o", str(out)]) == 0
    cases = read_cases_csv(out)
    assert [(c.layout, c.span2_m) for c in cases] == [
        ("double", 3.5), ("double", None), ("single", None)]


@pytest.mark.skipif(__import__("importlib").util.find_spec("dlubal") is None,
                    reason="dlubal.api not installed")
def test_rfem_objects_for_unequal_bays_load_every_surface():
    from clt_sizer.rfem_model import build_objects

    case = sized(span2=3.0)
    geom = build_case_geometry(case, Config())
    objects = build_objects(geom, case, Config())
    kinds = [type(o).__name__ for o in objects]
    assert kinds.count("Surface") == 16
    loads = [o for o in objects if type(o).__name__ == "SurfaceLoad"]
    assert all(list(o.surfaces) == list(range(1, 17)) for o in loads)
