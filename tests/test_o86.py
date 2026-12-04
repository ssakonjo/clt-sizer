"""Pure-Python CSA O86 punching shear / moment check (clt_sizer.o86).

Golden values were produced by the CSA O86 workbook ("Full panel- double span"
and "Full panel- single span" sheets) recalculated in LibreOffice with the
same inputs; the search-loop cases are rows of the "Cleaned" sheet as the
Excel macro sized them.
"""

import pytest

from clt_sizer.cases import Case
from clt_sizer.config import Config
from clt_sizer.o86 import (FIRE_UTIL_NOT_COMPUTABLE, PanelDesignInput,
                           design_panel, layout_for_sheet, size_panel)
from clt_sizer.o86_materials import E1_MAJOR, E1_MINOR, get_grade

REL = 1e-9
FIELDS = ("vp_util", "vp_fire_util", "plies", "mr_x", "mr_y", "mr_x_fire", "mr_y_fire")

P = PanelDesignInput
GOLDEN = {
    # double span: default workbook geometry, without and with fire
    "double_baseline_no_fire": (
        P(l1_m=3.2, w1_m=2.1, uls_load_kpa=10.6375, fire_load_kpa=7.55, plies=5,
          baseplate_mm=300),
        (0.9952335216571445, 0.0, 5, 87.79611749999998, 11.166079166666666, 0.0, 0.0)),
    "double_baseline_fire60": (
        P(l1_m=3.2, w1_m=2.1, uls_load_kpa=10.6375, fire_load_kpa=7.55, plies=5,
          baseplate_mm=300, fire_min=60),
        (0.9952335216571445, 0.5574756193156938, 5, 87.79611749999998,
         11.166079166666666, 61.02965377938033, 10.976848843826355)),
    "double_unequal_7ply_fire40": (
        P(l1_m=5.2, w1_m=3.4, l2_m=3.0, w2_m=2.6, uls_load_kpa=9.25, fire_load_kpa=6.5,
          plies=7, baseplate_mm=250, baseplate_weak_mm=300, fire_min=40, kd=0.9),
        (0.9996216522604803, 0.4417218967797684, 7, 139.6125735576923, 23.1818265,
         140.22990989583334, 34.9694990798611)),
    "double_unequal_9ply_fire120": (
        P(l1_m=6.0, w1_m=4.5, l2_m=2.5, w2_m=4.0, uls_load_kpa=12.0, fire_load_kpa=8.5,
          plies=9, baseplate_mm=400, fire_min=120, kd=0.8),
        (1.1230300367733594, 0.6217500086765284, 9, 192.33179717948718, 36.49863,
         187.6199165150364, 41.14058715277777)),
    "double_6ply_fire60": (
        P(l1_m=4.0, w1_m=3.0, l2_m=4.5, w2_m=3.0, uls_load_kpa=7.0, fire_load_kpa=5.0,
          plies=6, baseplate_mm=350, fire_min=60),
        (0.6351576660178571, 0.554394966230437, 6, 87.79611749999998, 25.757585,
         109.70114263221666, 17.834709780092588)),
    # 3 plies after 120 min: one residual layer, fire capacity not computable
    "double_3ply_fire120": (
        P(l1_m=3.0, w1_m=2.5, uls_load_kpa=4.0, fire_load_kpa=3.0, plies=3,
          baseplate_mm=400, fire_min=120),
        (4.827051947104038, 1e99, 3, 38.20987019230769, 1.28625, 2.7024999999999997, 0.0)),
    # single span
    "single_5ply_no_fire": (
        P(layout="single", l1_m=4.5, w1_m=3.5, uls_load_kpa=6.25, fire_load_kpa=4.5,
          plies=5, baseplate_mm=300, kd=0.85),
        (1.289875477367212, 0.0, 5, 74.626699875, 9.491167291666667, 0.0, 0.0)),
    "single_7ply_fire40": (
        P(layout="single", l1_m=5.0, w1_m=4.2, uls_load_kpa=8.0, fire_load_kpa=5.5,
          plies=7, baseplate_mm=250, fire_min=40),
        (1.0520981916720338, 1.051921381317147, 7, 155.1250817307692, 25.757585,
         140.22990989583334, 17.834709780092588)),
    "single_9ply_fire120": (
        P(layout="single", l1_m=5.8, w1_m=2.7, uls_load_kpa=11.0, fire_load_kpa=7.75,
          plies=9, baseplate_mm=350, baseplate_weak_mm=200, fire_min=120),
        (0.6423388811145941, 0.8134131730050425, 9, 240.41474647435894,
         45.62328749999999, 114.14062433381783, 8.837869787353581)),
    "single_8ply_fire60_other_grades": (
        P(layout="single", l1_m=3.3, w1_m=5.5, uls_load_kpa=5.5, fire_load_kpa=4.0,
          plies=8, baseplate_mm=200, baseplate_weak_mm=250, fire_min=60,
          major_grade="2100 Fb-1.8E SPF MSR", minor_grade="No. 3/Stud D.Fir-L"),
        (0.4700130662028518, 0.5834563261142348, 8, 167.3103532258064,
         29.957108999999996, 118.66943009949044, 5.662668786301145)),
}


@pytest.mark.parametrize("name", list(GOLDEN))
def test_matches_workbook(name):
    inp, expected = GOLDEN[name]
    res = design_panel(inp)
    for field, exp in zip(FIELDS, expected):
        assert getattr(res, field) == pytest.approx(exp, rel=REL, abs=1e-12), field


def test_double_span_shear_uses_both_bays():
    base = dict(l1_m=5.0, w1_m=3.0, uls_load_kpa=8.0, fire_load_kpa=5.0, fire_min=60)
    equal = design_panel(P(**base))                       # bay 2 defaults to bay 1
    unequal = design_panel(P(**base, l2_m=2.5, w2_m=3.0))
    assert equal.vf_kn == pytest.approx(2 * 5.0 * 3.0 * 8.0)
    assert unequal.vf_kn == pytest.approx((5.0 * 3.0 + 2.5 * 3.0) * 8.0)
    assert unequal.vp_util == pytest.approx(equal.vp_util * 22.5 / 30)
    assert unequal.vr_punching_kn == equal.vr_punching_kn   # capacity is geometry-free
    single = design_panel(P(**base, layout="single", l2_m=2.5, w2_m=3.0))
    assert single.vf_kn == pytest.approx(5.0 * 3.0 * 8.0)


def test_no_fire_gives_zero_fire_results():
    res = design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, fire_load_kpa=5, fire_min=0))
    assert (res.vp_fire_util, res.mr_x_fire, res.mr_y_fire) == (0.0, 0.0, 0.0)
    assert res.char_depth_mm is None and res.fire_plies == 0


@pytest.mark.parametrize("minutes, char", [(10, 6.5 + 3.5), (40, 33.0), (60, 46.0), (120, 85.0)])
def test_char_depth(minutes, char):
    res = design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, fire_load_kpa=5, plies=9,
                         fire_min=minutes))
    assert res.char_depth_mm == pytest.approx(char)


def test_three_plies_never_pass_fire():
    # Two residual layers or fewer: the workbook cannot evaluate the fire
    # punching capacity, so the utilisation is reported as 1e99.
    for minutes in (40, 60, 120):
        res = design_panel(P(l1_m=3, w1_m=2.5, uls_load_kpa=2, fire_load_kpa=1, plies=3,
                             fire_min=minutes))
        assert res.vp_fire_util == FIRE_UTIL_NOT_COMPUTABLE
        assert not res.passed


def test_single_span_layer6_gap_is_mirrored_and_can_be_switched_off():
    kw = dict(l1_m=5.0, w1_m=4.2, uls_load_kpa=8.0, fire_load_kpa=5.5, plies=7,
              baseplate_mm=250, fire_min=40)
    as_sheet = design_panel(P(layout="single", **kw))
    corrected = design_panel(P(layout="single", single_span_layer6_fire_gap=False, **kw))
    double = design_panel(P(layout="double", **kw))
    assert as_sheet.fire_plies == 5 and corrected.fire_plies == 6
    assert corrected.mr_y_fire == pytest.approx(double.mr_y_fire)
    assert as_sheet.mr_y_fire < corrected.mr_y_fire


def test_kfi_and_material_lookup():
    msr = design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, fire_load_kpa=5, fire_min=60))
    sawn = design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, fire_load_kpa=5, fire_min=60,
                          major_grade="No. 1/No. 2 SPF", minor_grade=E1_MINOR))
    assert msr.kfi == 1.25 and sawn.kfi == 1.5
    forced = design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, fire_load_kpa=5, fire_min=60,
                            kfi=1.5))
    assert forced.mr_x_fire == pytest.approx(msr.mr_x_fire * 1.5 / 1.25)
    assert get_grade("s.s. spf").name == "S.S. SPF "
    assert get_grade(E1_MAJOR).E_perp == pytest.approx(11700 / 30)
    with pytest.raises(KeyError):
        get_grade("Glulam 24f")


def test_invalid_inputs():
    with pytest.raises(ValueError):
        design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, layout="triple"))
    with pytest.raises(ValueError):
        design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, plies=12))
    with pytest.raises(ValueError):
        design_panel(P(l1_m=4, w1_m=3, uls_load_kpa=8, plies=3, layer_orientations=[0, 45, 0]))


# --- search loop -------------------------------------------------------------

# (id, short, long, sdl, live, fire) -> (baseplate, plies, vp, vp_fire, mr_x, mr_y,
# mr_x_fire, mr_y_fire), as stored by the Excel macro in "Cleaned".
CLEANED = [
    (("1.1", 3.0, 4.5, 2.5, 1.9, 120),
     (200, 7, 0.761806431953982, 0.7998514987443232, 145.88068111144975,
      24.222607986163915, 98.30288431158533, 17.834709780092588)),
    (("2.1", 3.0, 4.5, 2.5, 1.9, 60),
     (400, 5, 0.9656497481497669, 0.5125606810964951, 82.56406557174071,
      10.50065673457502, 61.02965377938033, 10.976848843826355)),
    (("3.2", 3.0, 4.5, 2.75, 1.9, 40),
     (200, 7, 0.819689477121872, 0.40978047870015377, 142.67015927733686,
      23.689520182993306, 140.22990989583334, 34.9694990798611)),
    (("4.1", 3.0, 4.5, 2.5, 1.9, 0),
     (400, 5, 0.9656497481497669, 0.0, 82.56406557174071, 10.50065673457502, 0.0, 0.0)),
    (("21.6", 2.565, 6.4, 2.75, 4.8, 120),
     (250, 9, 0.9319720189046422, 0.6873648242230123, 240.41474647435894,
      45.62328749999999, 187.6199165150364, 41.14058715277777)),
]


@pytest.mark.parametrize("args, expected", CLEANED, ids=[a[0] for a, _ in CLEANED])
def test_size_panel_reproduces_macro(args, expected):
    case = Case(*args)
    result = size_panel(case, Config())
    assert result.passed and not case.sizing_failed
    bp, plies, *floats = expected
    assert (case.baseplate_mm, case.plies, case.rating) == (bp, plies, "E1")
    got = (case.vp_util, case.vp_fire_util, case.mr_x, case.mr_y,
           case.mr_x_fire, case.mr_y_fire)
    assert got == pytest.approx(tuple(floats), rel=REL, abs=1e-12)
    assert (result.plies, result.baseplate_mm) == (plies, bp)


def test_size_panel_search_order_and_trial_count():
    # 2.1 passes at 5 plies / 400 mm: 3 plies (5 plates) then 5 plies x 5 plates.
    case = Case("2.1", 3.0, 4.5, 2.5, 1.9, 60)
    result = size_panel(case, Config())
    assert result.trials == 10


def test_size_panel_failure_clears_case():
    case = Case("x", 6.0, 6.0, 30.0, 30.0, 120, baseplate_mm=999, plies=3, mr_x=1.0,
                rating="E1")
    result = size_panel(case, Config())
    assert not result.passed and result.trials == 20
    assert case.sizing_failed
    assert all(getattr(case, f) is None for f in
               ("baseplate_mm", "plies", "vp_util", "vp_fire_util",
                "mr_x", "mr_y", "mr_x_fire", "mr_y_fire"))
    assert case.rating == "E1"          # the grade is an input and is kept


def test_size_panel_layout_follows_the_case():
    assert layout_for_sheet("Full panel- double span") == "double"
    assert layout_for_sheet("Full panel- single span") == "single"
    single = Case("s", 3.0, 4.5, 2.5, 1.9, 0, layout="single")
    double = Case("d", 3.0, 4.5, 2.5, 1.9, 0)
    size_panel(single, Config())
    size_panel(double, Config())
    # Half the loaded area on the single-span sheet: a smaller plate passes.
    assert (single.plies, single.baseplate_mm) == (5, 300)
    assert (double.plies, double.baseplate_mm) == (5, 400)
    assert single.vp_util == pytest.approx(0.9553490047775773, rel=REL)


def test_size_panel_rejects_too_many_plies():
    cfg = Config()
    cfg.sizing.plies = [13]
    with pytest.raises(ValueError):
        size_panel(Case("x", 3.0, 4.5, 2.5, 1.9, 0), cfg)


def test_pipeline_sizes_with_builtin_calculation_by_default():
    from clt_sizer.pipeline import run_sizing

    cases = [Case("a", 3.0, 4.5, 2.5, 1.9, 60), Case("b", 3.0, 4.5, 2.5, 1.9, 0, layout="single")]
    assert Config().sizing.backend == "builtin"
    assert run_sizing(cases, Config()) == {}
    assert all(c.is_sized for c in cases)


def test_second_bay_changes_the_loaded_area():
    equal = Case("e", 3.0, 4.5, 2.5, 4.8, 0)
    longer = Case("l", 3.0, 4.5, 2.5, 4.8, 0, span2_m=6.0)
    size_panel(equal, Config())
    size_panel(longer, Config())
    assert (longer.plies, longer.baseplate_mm, longer.vp_util) != (
        equal.plies, equal.baseplate_mm, equal.vp_util)
    explicit = Case("x", 3.0, 4.5, 2.5, 4.8, 0, span2_m=4.5)
    size_panel(explicit, Config())
    assert explicit.vp_util == equal.vp_util


def test_layer6_fire_gap_follows_config():
    as_sheet, corrected = Config(), Config()
    as_sheet.sizing.plies = corrected.sizing.plies = [7]   # layer 6 exists
    assert corrected.sizing.single_span_layer6_fire_gap is False   # default: corrected
    as_sheet.sizing.single_span_layer6_fire_gap = True
    a = Case("a", 3.0, 4.5, 2.5, 1.9, 60, layout="single")
    b = Case("b", 3.0, 4.5, 2.5, 1.9, 60, layout="single")
    size_panel(a, as_sheet)
    size_panel(b, corrected)
    assert a.plies == b.plies == 7
    assert a.mr_y_fire < b.mr_y_fire       # the workbook drops layer 6 in fire


def test_backend_must_be_known(tmp_path):
    from clt_sizer.config import load_config

    p = tmp_path / "c.toml"
    p.write_text('[sizing]\nbackend = "abacus"\n')
    with pytest.raises(ValueError, match="backend"):
        load_config(p)
