"""RfemRunner.run_case against a fake RFEM (needs the dlubal.api SDK, not RFEM)."""

import importlib.util
from types import SimpleNamespace

import pandas as pd
import pytest

from clt_sizer.config import Config
from clt_sizer.excel_io import write_results_workbook
from clt_sizer.geometry import build_case_geometry
from clt_sizer.results import check_case
from test_results import _tables, cleaned_row_4

pytestmark = pytest.mark.skipif(importlib.util.find_spec("dlubal") is None,
                                reason="dlubal.api not installed")

MESSAGES = pd.DataFrame({"type": ["Warning"], "description": ["Mesh: small elements near node 12"]})


class FakeApp:
    def __init__(self, succeeded=True, solved=(1, 2, 3, 4), case=None):
        self.succeeded = succeeded
        self.solved = set(solved)
        self.tables = _tables(build_case_geometry(case, Config()))
        self.calls = []

    def open_model(self, path):
        self.calls.append(("open", path))
        return "model-1"

    def create_object_list(self, objects, model_id):
        self.calls.append(("create", len(objects)))

    def calculate_all(self, skip_warnings, model_id):
        return SimpleNamespace(succeeded=self.succeeded, message="Some errors and warnings occurred",
                               data="")

    def has_results(self, loading, model_id):
        return SimpleNamespace(value=loading.no in self.solved)

    def get_result_table(self, table, loading, model_id):
        from dlubal.api import rfem

        if table == rfem.results.ResultTable.ERRORS_AND_WARNINGS_TABLE:
            return SimpleNamespace(data=MESSAGES)
        return SimpleNamespace(data=self.tables[loading.no])

    def save_model(self, model_id, path):
        self.calls.append(("save", path))

    def close_model(self, save_changes, model_id):
        self.calls.append(("close", save_changes))


def runner_for(app, tmp_path, save=True):
    from clt_sizer.rfem_model import RfemRunner

    config = Config()
    config.template.model_path = str(tmp_path / "template.rf6")
    if save:
        config.rfem.save_models_dir = str(tmp_path / "out")
    runner = RfemRunner(config)
    runner.app = app
    return runner


def blank_case():
    case = cleaned_row_4()
    for f in ("mx_f", "my_f", "mx_fire_f", "my_fire_f", "defl_long_term_mm", "defl_creep_mm"):
        setattr(case, f, None)
    return case


def test_clean_run_reads_results_and_closes_without_saving_template(tmp_path):
    case = blank_case()
    app = FakeApp(case=case)
    runner = runner_for(app, tmp_path)
    runner.run_case(case)
    assert case.mx_f == -35.1166 and case.defl_creep_mm == 5.5001
    assert runner.messages == {}
    assert app.calls[-1] == ("close", False)
    assert app.calls[-2][0] == "save" and app.calls[-2][1].endswith("case_1.1.rf6")


def test_warnings_with_results_still_reads_results(tmp_path):
    case = blank_case()
    runner = runner_for(FakeApp(succeeded=False, case=case), tmp_path)
    runner.run_case(case)
    assert case.mx_f == -35.1166
    assert "small elements" in runner.messages["1.1"]


def test_missing_results_fails_with_rfem_messages_and_still_saves(tmp_path):
    case = blank_case()
    app = FakeApp(succeeded=False, solved=(1, 3, 4), case=case)
    runner = runner_for(app, tmp_path)
    with pytest.raises(RuntimeError, match=r"(?s)no results for CO2.*small elements"):
        runner.run_case(case)
    assert [c[0] for c in app.calls[-2:]] == ["save", "close"]
    assert app.calls[-1] == ("close", False)


def test_warnings_reach_results_workbook(tmp_path):
    from openpyxl import load_workbook

    case = cleaned_row_4()
    path = write_results_workbook(tmp_path / "r.xlsx", [case], [check_case(case, Config())],
                                  {}, {"1.1": "type description\nWarning  Mesh: small elements"})
    wb = load_workbook(path)
    notes = [c.value for c in wb["Results"][2]][-1]
    assert "RFEM reported warnings" in notes
    assert wb["RFEM messages"]["C3"].value == "Warning  Mesh: small elements"
