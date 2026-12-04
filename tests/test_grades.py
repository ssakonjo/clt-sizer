"""CLT grades per case (E1, V2, ...) and re-running cases with another grade."""

import pytest

from clt_sizer.cases import Case, generate_cases, read_cases_csv, refresh_changed, write_cases_csv
from clt_sizer.config import Config, load_config
from clt_sizer.geometry import thickness_numbers
from clt_sizer.o86 import PanelDesignInput, design_panel, size_panel
from clt_sizer.o86_materials import RATINGS, layup_for


def test_presets_resolve_to_workbook_grades():
    assert layup_for("e1") == ("1950 Fb-1.7E SPF MSR", "No. 3/Stud SPF")
    assert layup_for("V2") == ("No. 1/No. 2 SPF ", "No. 3/Stud SPF")   # single-span sheet
    for name in RATINGS:
        layup_for(name)
    with pytest.raises(ValueError, match="Unknown grade"):
        layup_for("Z9")
    assert layup_for("X1", {"x1": ["2100 Fb-1.8E SPF MSR", "No. 3/Stud SPF"]})[0].startswith("2100")


def test_size_panel_uses_the_case_grade():
    e1 = Case("a", 3.0, 4.5, 2.5, 1.9, 60, rating="E1")
    v2 = Case("b", 3.0, 4.5, 2.5, 1.9, 60, rating="V2")
    size_panel(e1, Config())
    size_panel(v2, Config())
    assert v2.rating == "V2"
    expected = design_panel(PanelDesignInput(
        layout="double", l1_m=4.5, w1_m=3.0, l2_m=4.5, w2_m=3.0,
        uls_load_kpa=1.25 * 2.5 + 1.5 * 1.9, fire_load_kpa=2.5 + 1.9, plies=v2.plies,
        baseplate_mm=v2.baseplate_mm, baseplate_weak_mm=v2.baseplate_mm, fire_min=60,
        kd=v2.kd, major_grade="No. 1/No. 2 SPF ", minor_grade="No. 3/Stud SPF",
        single_span_layer6_fire_gap=False))
    assert v2.mr_x == expected.mr_x and v2.vp_util == expected.vp_util
    assert v2.mr_x < e1.mr_x * 1.0 or v2.plies > e1.plies    # V2 is weaker in bending


def test_blank_grade_uses_config_default():
    case = Case("a", 3.0, 4.5, 2.5, 1.9, 0)
    cfg = Config()
    cfg.sizing.rating = "V2"
    size_panel(case, cfg)
    assert case.rating == "V2"


def test_rfem_refuses_grade_without_template_thicknesses(tmp_path):
    case = Case("a", 3.0, 4.5, 2.5, 1.9, 60, rating="V2", plies=7, baseplate_mm=300)
    with pytest.raises(ValueError, match=r"no V2 thicknesses.*template.grades.V2"):
        thickness_numbers(case, Config())
    path = tmp_path / "c.toml"
    path.write_text('[template.grades.V2.normal_thickness]\n7 = 13\n'
                    '[template.grades.V2.fire_thickness]\n"7x60" = 14\n')
    cfg = load_config(path)
    assert thickness_numbers(case, cfg) == (13, 14)
    case.fire_min = 120
    with pytest.raises(ValueError, match="for grade V2 for 7-ply at 120"):
        thickness_numbers(case, cfg)
    assert thickness_numbers(Case("e", 3, 4.5, 2.5, 1.9, 60, rating="E1", plies=7,
                                  baseplate_mm=300), cfg) == (2, 7)


def test_custom_grades_in_config(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[sizing.ratings]\nX1 = ["2100 Fb-1.8E SPF MSR", "No. 3/Stud SPF"]\n')
    case = Case("a", 3.0, 4.5, 2.5, 1.9, 0, rating="x1")
    size_panel(case, load_config(path))
    assert case.rating == "X1" and case.is_sized


def test_generator_and_csv_carry_grades(tmp_path):
    cases = generate_cases([(3, 4.5)], [2.5], [1.9], [0], ["double", "single"], ["E1", "v2"])
    assert [(c.id, c.rating, c.layout) for c in cases] == [
        ("1.1", "E1", "double"), ("2.1", "E1", "single"),
        ("3.1", "V2", "double"), ("4.1", "V2", "single")]
    write_cases_csv(cases, tmp_path / "c.csv")
    assert [c.rating for c in read_cases_csv(tmp_path / "c.csv")] == ["E1", "E1", "V2", "V2"]


def test_changing_a_grade_clears_that_case_only():
    old = [Case("1", 3.0, 4.5, 2.5, 1.9, 0, rating="E1"), Case("2", 3.0, 4.5, 2.5, 1.9, 0, rating="E1")]
    for c in old:
        size_panel(c, Config())
        c.mx_f, c.defl_creep_mm = -30.0, 5.0
    new = [Case(**{**c.__dict__}) for c in old]
    new[1].rating = "V2"
    assert refresh_changed(old, new) == ["2"]
    assert new[0].is_sized and new[0].mx_f == -30.0
    assert not new[1].is_sized and new[1].mx_f is None and new[1].rating == "V2"
