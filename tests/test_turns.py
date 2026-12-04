"""Taking turns with the CLT licence: early stop, saved progress, carry on."""

import pytest

from clt_sizer.cases import read_cases_csv
from clt_sizer.cli import main
from clt_sizer.config import Config
from clt_sizer.pipeline import NOT_RUN, has_rfem_results, run_batch, run_rfem
from test_results import cleaned_row_4

pytest.importorskip("dlubal", reason="NoResultsError lives in rfem_model (dlubal.api)")
from clt_sizer.rfem_model import NoResultsError  # noqa: E402


def blank(case_id):
    case = cleaned_row_4()
    case.id = case_id
    for f in ("mx_f", "my_f", "mx_fire_f", "my_fire_f", "defl_long_term_mm", "defl_creep_mm"):
        setattr(case, f, None)
    return case


class Runner:
    """Fake RFEM: 'ok' fills results; 'demo' = no results at all; 'part' = some."""

    def __init__(self, plan):
        self.plan = dict(plan)
        self.calls = []
        self.messages = {}

    def run_case(self, case):
        self.calls.append(case.id)
        kind = self.plan.get(case.id, "ok")
        if kind == "demo":
            raise NoResultsError("no results for CO1, CO2, CO3, CO4", [1, 2, 3, 4], 4)
        if kind == "part":
            raise NoResultsError("no results for CO2", [2], 4)
        if kind == "boom":
            raise RuntimeError("boom")
        filled = cleaned_row_4()
        for f in ("mx_f", "my_f", "mx_fire_f", "my_fire_f", "defl_long_term_mm", "defl_creep_mm"):
            setattr(case, f, getattr(filled, f))


def test_stops_after_two_cases_without_any_results():
    cases = [blank(f"1.{i}") for i in range(1, 6)]
    runner = Runner({"1.2": "demo", "1.3": "demo"})
    errors = run_rfem(cases, Config(), runner=runner)
    assert runner.calls == ["1.1", "1.2", "1.3"]
    assert errors["1.4"] == errors["1.5"] == NOT_RUN
    assert "licence" in errors["batch"]
    assert has_rfem_results(cases[0])


def test_partial_results_or_other_errors_do_not_stop_the_batch():
    cases = [blank(f"1.{i}") for i in range(1, 6)]
    runner = Runner({"1.1": "demo", "1.2": "part", "1.3": "demo", "1.4": "boom"})
    errors = run_rfem(cases, Config(), runner=runner)
    assert runner.calls == ["1.1", "1.2", "1.3", "1.4", "1.5"]
    assert "batch" not in errors


def test_skip_done_only_runs_cases_without_results():
    done, todo = cleaned_row_4(), blank("2.1")
    runner = Runner({})
    run_rfem([done, todo], Config(), runner=runner, skip_done=True)
    assert runner.calls == ["2.1"]
    runner = Runner({})
    run_rfem([done, blank("2.1")], Config(), runner=runner)
    assert runner.calls == ["1.1", "2.1"]


def test_progress_saved_after_every_case_and_carried_on(tmp_path, monkeypatch):
    from clt_sizer import pipeline

    path = tmp_path / "progress.csv"
    cases = [blank(f"1.{i}") for i in range(1, 5)]
    runner = Runner({"1.3": "demo", "1.4": "demo"})
    seen = []

    def fake_run_rfem(cases_, config, progress, **kw):
        def saver(case):
            kw["on_case_done"](case)
            seen.append(len([c for c in read_cases_csv(path) if has_rfem_results(c)]))
        return run_rfem(cases_, config, progress, runner=runner,
                        warnings=kw["warnings"], skip_done=kw["skip_done"], on_case_done=saver)

    monkeypatch.setattr(pipeline, "run_rfem", fake_run_rfem)
    batch = run_batch(cases, Config(), size=False, checkpoint=path)
    assert seen == [1, 2, 2, 2]          # saved after each case, results kept
    assert set(batch.errors) == {"1.3", "1.4"}

    # Next turn: load the saved file and carry on.
    again = read_cases_csv(path)
    runner2 = Runner({})
    run_rfem(again, Config(), runner=runner2, skip_done=True)
    assert runner2.calls == ["1.3", "1.4"]
    assert all(has_rfem_results(c) for c in again)


def test_cli_run_writes_checkpoint_and_skip_done_flag(tmp_path, capsys):
    from clt_sizer.cases import write_cases_csv

    src = tmp_path / "c.csv"
    write_cases_csv([cleaned_row_4()], src)
    out = tmp_path / "r.xlsx"
    assert main(["run", str(src), "--no-rfem", "--skip-done", "-o", str(out)]) == 0
    assert (tmp_path / "r_cases.csv").is_file()
    assert "Progress saved after every case" in capsys.readouterr().out
