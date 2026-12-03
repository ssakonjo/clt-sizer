import pytest
from openpyxl import Workbook

from clt_sizer.cases import Case, generate_cases, read_cases, read_cases_csv, write_cases_csv


def test_kd_matches_cleaned_sheet_formula():
    # =IF(D/E>=1, MAX(1-0.5*LOG10(D/E), 0.65), 1)
    assert Case("x", 3, 4.5, 2.5, 1.9, 0).kd == pytest.approx(0.9404068, abs=1e-6)
    assert Case("x", 3, 4.5, 2.5, 4.8, 0).kd == 1.0
    assert Case("x", 3, 4.5, 100, 1, 0).kd == 0.65


def test_generate_matches_cleaned_layout():
    cases = generate_cases([(3, 4.5), (3.5, 4.5)], [2.5, 2.75], [1.9, 4.8], [120, 60, 40, 0])
    assert len(cases) == 2 * 4 * 4
    first = [(c.id, c.sdl_kpa, c.live_kpa, c.fire_min) for c in cases[:5]]
    assert first == [("1.1", 2.5, 1.9, 120), ("1.2", 2.75, 1.9, 120),
                     ("1.3", 2.5, 4.8, 120), ("1.4", 2.75, 4.8, 120),
                     ("2.1", 2.5, 1.9, 60)]
    assert cases[16].id == "5.1" and cases[16].short_m == 3.5


def test_csv_round_trip(tmp_path):
    cases = generate_cases([(3, 4.5)], [2.5], [1.9], [60])
    cases[0].baseplate_mm, cases[0].plies = 300, 7
    path = tmp_path / "cases.csv"
    write_cases_csv(cases, path)
    back = read_cases_csv(path)
    assert back == cases


def test_blank_table_cells_are_missing_not_nan():
    import pandas as pd
    from dataclasses import asdict
    from clt_sizer.cases import case_from_mapping

    df = pd.DataFrame([asdict(Case("1.1", 3, 4.5, 2.5, 1.9, 60))])
    case = case_from_mapping(df.to_dict("records")[0])
    assert case.mx_f is None and case.baseplate_mm is None and case.plies is None


def test_read_cleaned_sheet(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Cleaned"
    ws.append([1, 2, 3])
    ws.append(["", "Spans"])
    ws.append(["ID", "Short", "Long"])
    row = [1.1, 3, 4.5, 2.5, 1.9, 120, "=1", 200, 0.76, 0.80, 7] + [None] * 5 + \
          ["E1", 145.88, 24.22, 98.30, 17.83, -35.1166, 13.8424, -24.9139, 8.1806, 4.4939, 5.5001]
    ws.append(row)
    ws.append([1.2, 3, 4.5, 2.75, 1.9, 120, None, "FAIL"])
    path = tmp_path / "point.xlsx"
    wb.save(path)

    cases = read_cases(path)
    assert [c.id for c in cases] == ["1.1", "1.2"]
    a, b = cases
    assert (a.baseplate_mm, a.plies, a.mr_x, a.mx_f, a.defl_creep_mm) == (200, 7, 145.88, -35.1166, 5.5001)
    assert a.is_sized
    assert b.sizing_failed and not b.is_sized and b.baseplate_mm is None
