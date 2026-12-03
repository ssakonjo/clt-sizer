import importlib.util

import pandas as pd
import pytest

from clt_sizer.cases import Case
from clt_sizer.config import Config
from clt_sizer.geometry import build_case_geometry
from clt_sizer.pipeline import run_rfem
from clt_sizer.results import apply_tables, check_case


def cleaned_row_4():
    """Row 4 (case 1.1) of the "Cleaned" sheet."""
    return Case("1.1", 3, 4.5, 2.5, 1.9, 120, baseplate_mm=200, plies=7,
                vp_util=0.7618, vp_fire_util=0.7999, rating="E1",
                mr_x=145.88068111144975, mr_y=24.222607986163915,
                mr_x_fire=98.30288431158533, mr_y_fire=17.834709780092588,
                mx_f=-35.1166, my_f=13.8424, mx_fire_f=-24.9139, my_fire_f=8.1806,
                defl_long_term_mm=4.4939, defl_creep_mm=5.5001)


def test_checks_reproduce_cleaned_sheet_with_abs_moments():
    res = check_case(cleaned_row_4(), Config())
    assert res.mx_util == pytest.approx(35.1166 / 145.88068111144975)   # sheet shows -0.2407
    assert res.my_util == pytest.approx(13.8424 / 24.222607986163915)
    assert res.mx_fire_util == pytest.approx(24.9139 / 98.30288431158533)
    diag = (3 ** 2 + 4.5 ** 2) ** 0.5 * 1000
    assert res.long_term_ratio == pytest.approx(diag / 4.4939)   # = AB4
    assert res.creep_ratio == pytest.approx(diag / 5.5001)
    assert res.passed and res.status == "PASS"


def test_negative_moment_over_capacity_fails():
    case = cleaned_row_4()
    case.mx_f = -150.0
    res = check_case(case, Config())
    assert res.status == "FAIL" and "Mx utilisation" in res.failures[0]


def test_deflection_limit_and_incomplete():
    case = cleaned_row_4()
    case.defl_creep_mm = 40.0
    assert "creep deflection" in check_case(case, Config()).failures[0]
    case = cleaned_row_4()
    case.defl_creep_mm = None
    assert check_case(case, Config()).status == "INCOMPLETE"


def _tables(geom):
    amb, fire = geom.ambient_surfaces, geom.fire_surfaces
    moments = pd.DataFrame({
        "surface_no": amb + fire,
        "m_x": [-35116.6 if s == 7 else 1000.0 for s in amb] + [-24913.9 if s == 14 else 10 for s in fire],
        "m_y": [13842.4 if s == 3 else -100.0 for s in amb] + [8180.6 if s == 9 else 1 for s in fire],
    })
    # fire panel deflects more but must be ignored for CO3/CO4
    defl = pd.DataFrame({"surface_no": amb + fire,
                         "u_z": [-0.0044939 if s == 7 else 0 for s in amb] + [0.5] * 7})
    defl2 = defl.assign(u_z=defl["u_z"] * 5.5001 / 4.4939)
    return {1: moments, 2: moments, 3: defl, 4: defl2}


def test_apply_tables_picks_governing_values_per_panel():
    case = cleaned_row_4()
    geom = build_case_geometry(case, Config())
    for f in ("mx_f", "my_f", "mx_fire_f", "my_fire_f", "defl_long_term_mm", "defl_creep_mm"):
        setattr(case, f, None)
    apply_tables(case, _tables(geom), geom.ambient_surfaces, geom.fire_surfaces, Config())
    assert (case.mx_f, case.my_f) == (-35.1166, 13.8424)
    assert (case.mx_fire_f, case.my_fire_f) == (-24.9139, 8.1806)
    assert case.defl_long_term_mm == 4.4939 and case.defl_creep_mm == 5.5001


def test_apply_tables_reports_missing_columns():
    case = cleaned_row_4()
    geom = build_case_geometry(case, Config())
    tables = _tables(geom)
    tables[1] = tables[1].drop(columns=["m_y"])
    with pytest.raises(ValueError, match="m_y"):
        apply_tables(case, tables, geom.ambient_surfaces, geom.fire_surfaces, Config())


def test_run_rfem_keeps_going_after_a_failure():
    good, bad, unsized = cleaned_row_4(), cleaned_row_4(), cleaned_row_4()
    bad.id, unsized.id = "1.2", "1.3"
    bad.plies = 3           # not in template -> local geometry error, never sent
    unsized.baseplate_mm = None

    class Runner:
        calls = []

        def run_case(self, case):
            self.calls.append(case.id)

    runner = Runner()
    errors = run_rfem([good, bad, unsized], Config(), runner=runner)
    assert runner.calls == ["1.1"]
    assert list(errors) == ["1.2"] and "3-ply" in errors["1.2"]


@pytest.mark.skipif(importlib.util.find_spec("dlubal") is None, reason="dlubal.api not installed")
def test_build_objects_with_real_sdk():
    from clt_sizer.rfem_model import build_objects

    case = cleaned_row_4()
    geom = build_case_geometry(case, Config())
    objects = build_objects(geom, case, Config())
    kinds = [type(o).__name__ for o in objects]
    assert kinds.count("Node") == len(geom.nodes)
    assert kinds.count("Line") == len(geom.lines)
    assert kinds.count("Surface") == 14
    loads = [o for o in objects if type(o).__name__ == "SurfaceLoad"]
    assert [(l.load_case, l.uniform_magnitude) for l in loads] == [(2, 2500.0), (3, 1900.0)]
    assert list(loads[0].surfaces) == list(range(1, 15))
