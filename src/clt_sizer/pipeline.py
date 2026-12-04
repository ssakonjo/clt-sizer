"""Run a batch of cases end to end; one failing case never stops the batch."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .cases import RFEM_FIELDS, Case, write_cases_csv
from .config import Config
from .geometry import build_case_geometry
from .results import CheckResult, check_case

Progress = Callable[[int, int, str], None]
CaseDone = Callable[[Case], None]

# Consecutive cases with no results at all before the batch stops: almost
# always the CLT licence (Multilayer Surfaces add-on) is not on this PC.
STOP_AFTER_NO_RESULTS = 2
LICENCE_HINT = (
    "RFEM produced no results for {n} cases in a row, so the batch was stopped "
    "to save time and API requests. This usually means RFEM is in demo mode "
    "because the CLT licence (Multilayer Surfaces add-on) is not on this PC: "
    "someone else may have borrowed it. In RFEM, check the licence (Options > "
    "Licence), get the licence, then run again; cases that already have "
    "results are skipped.")
NOT_RUN = "not run: the batch was stopped (see the first errors)"


@dataclass
class BatchResult:
    cases: list[Case]
    checks: list[CheckResult] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    warnings: dict[str, str] = field(default_factory=dict)   # RFEM messages
    seconds: float = 0.0

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for case, check in zip(self.cases, self.checks):
            status = "ERROR" if case.id in self.errors else check.status
            counts[status] = counts.get(status, 0) + 1
        parts = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
        return f"{len(self.cases)} cases in {self.seconds:.0f} s ({parts})"


def _noop(i, n, msg):
    pass


def run_sizing(cases: list[Case], config: Config, progress: Progress = _noop,
               sheet=None) -> dict[str, str]:
    """Baseplate/ply sizing: built-in CSA O86 calculation, or the workbook in Excel.

    `sheet` (a DesignSheet) forces the Excel-style backend, e.g. for tests.
    """
    from .o86 import size_panel
    from .sizing import open_design_sheet, size_case

    errors = {}
    excel = sheet is not None or config.sizing.backend == "excel"
    own_sheet = excel and sheet is None
    if own_sheet:
        sheet = open_design_sheet(config)
    try:
        for i, case in enumerate(cases):
            progress(i, len(cases), f"Sizing case {case.id}")
            try:
                result = (size_case(sheet, case, config) if excel
                          else size_panel(case, config))
                if not result.passed:
                    progress(i, len(cases), f"Case {case.id}: no ply/baseplate passes")
            except Exception as exc:  # keep going, report at the end
                errors[case.id] = f"sizing: {exc}"
    finally:
        if own_sheet:
            sheet.close()
    progress(len(cases), len(cases), "Sizing done")
    return errors


def has_rfem_results(case: Case) -> bool:
    return all(getattr(case, name) is not None for name in RFEM_FIELDS)


def run_rfem(cases: list[Case], config: Config, progress: Progress = _noop,
             runner=None, warnings: dict[str, str] | None = None,
             skip_done: bool = False, on_case_done: CaseDone | None = None) -> dict[str, str]:
    """Model, solve and read back every sized case in RFEM.

    Returns errors by case id. RFEM's warnings for cases that still produced
    results are added to `warnings` when a dict is given. With `skip_done`,
    cases that already have RFEM results are left alone (to carry on after a
    stop). `on_case_done(case)` is called after every case, e.g. to save
    progress. The batch stops early when RFEM produces no results at all for
    several cases in a row (licence not available).
    """
    from .rfem_model import NoResultsError, RfemRunner

    errors = {}
    todo = [c for c in cases if c.is_sized and not (skip_done and has_rfem_results(c))]
    # Validate every case locally before opening RFEM (no billable requests).
    for case in list(todo):
        try:
            build_case_geometry(case, config)
        except Exception as exc:
            errors[case.id] = f"geometry: {exc}"
            todo.remove(case)

    def solve_all(r):
        no_results_in_a_row = 0
        for i, case in enumerate(todo):
            if no_results_in_a_row >= STOP_AFTER_NO_RESULTS:
                for rest in todo[i:]:
                    errors[rest.id] = NOT_RUN
                errors["batch"] = LICENCE_HINT.format(n=no_results_in_a_row)
                progress(i, len(todo), "Stopped: RFEM is producing no results "
                         "(is the CLT licence on this PC?)")
                break
            progress(i, len(todo), f"RFEM case {case.id}")
            try:
                r.run_case(case)
                no_results_in_a_row = 0
            except NoResultsError as exc:
                errors[case.id] = f"rfem: {exc}"
                no_results_in_a_row = no_results_in_a_row + 1 if exc.all_missing else 0
            except Exception as exc:
                errors[case.id] = f"rfem: {exc}"
                no_results_in_a_row = 0
            if warnings is not None:
                warnings.update(getattr(r, "messages", {}))
            if on_case_done is not None:
                on_case_done(case)

    if todo:
        if runner is not None:
            solve_all(runner)
        else:
            with RfemRunner(config) as r:
                solve_all(r)
    progress(len(todo), len(todo), "RFEM done")
    return errors


def checkpoint_saver(cases: list[Case], path) -> CaseDone:
    """on_case_done callback that rewrites all cases to a CSV after each case.

    The CSV can be loaded again to carry on later (with skip_done).
    """
    def save(_case):
        write_cases_csv(cases, path)
    return save


def run_batch(cases: list[Case], config: Config, size: bool = True,
              rfem: bool = True, progress: Progress = _noop,
              skip_done: bool = False, checkpoint=None) -> BatchResult:
    """Size and/or solve a batch. `checkpoint`: CSV path saved after every case."""
    start = time.time()
    batch = BatchResult(cases=cases)
    if size:
        # Sizing is instant and RFEM results depend on it: when carrying on,
        # only size cases that have no RFEM results yet.
        to_size = [c for c in cases if not (skip_done and has_rfem_results(c))]
        batch.errors.update(run_sizing(to_size, config, progress))
        if checkpoint:
            write_cases_csv(cases, checkpoint)
    if rfem:
        batch.errors.update(run_rfem(
            cases, config, progress, warnings=batch.warnings, skip_done=skip_done,
            on_case_done=checkpoint_saver(cases, checkpoint) if checkpoint else None))
    if checkpoint:
        write_cases_csv(cases, checkpoint)
    batch.checks = [check_case(c, config) for c in cases]
    batch.seconds = time.time() - start
    return batch
