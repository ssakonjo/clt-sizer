from openpyxl import load_workbook

from clt_sizer.cli import main
from clt_sizer.cases import read_cases_csv
from clt_sizer.config import load_config
from clt_sizer.excel_io import write_results_workbook
from clt_sizer.results import check_case
from test_results import cleaned_row_4


def test_example_config_loads(tmp_path):
    target = tmp_path / "config.toml"
    main(["init-config", "-o", str(target)])
    config = load_config(target)
    assert config.template.fire_thickness[(7, 120)] == 8
    assert config.template.normal_thickness == {5: 1, 7: 2, 9: 3}
    assert config.rfem.api_key_name == ""


def test_generate_command(tmp_path):
    out = tmp_path / "cases.csv"
    main(["generate", "--span", "3x4.5", "3.5x4.5", "--sdl", "2.5", "2.75",
          "--live", "1.9", "4.8", "--fire", "120", "60", "-o", str(out)])
    assert len(read_cases_csv(out)) == 16


def test_results_workbook(tmp_path):
    case = cleaned_row_4()
    path = write_results_workbook(tmp_path / "r.xlsx", [case], [check_case(case, load_config())])
    ws = load_workbook(path).active
    header = [c.value for c in ws[1]]
    row = dict(zip(header, [c.value for c in ws[2]]))
    assert row["ID"] == "1.1" and row["Status"] == "PASS"
    assert row["Mx util"] == round(35.1166 / 145.88068111144975, 4)


def test_preview_writes_png(tmp_path):
    case = cleaned_row_4()
    from clt_sizer.cases import write_cases_csv

    csv_path = tmp_path / "c.csv"
    write_cases_csv([case], csv_path)
    main(["preview", str(csv_path), "-o", str(tmp_path / "png")])
    assert (tmp_path / "png" / "case_1.1.png").stat().st_size > 10_000
