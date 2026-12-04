"""Run a batch of cases end to end; one failing case never stops the batch."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .cases import Case
from .config import Config
from .geometry import build_case_geometry
from .results import CheckResult, check_case

Progress = Callable[[int, int, str], None]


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


def run_rfem(cases: list[Case], config: Config, progress: Progress = _noop,
             runner=None, warnings: dict[str, str] | None = None) -> dict[str, str]:
    """Model, solve and read back every sized case in RFEM.

    Returns errors by case id. RFEM's warnings for cases that still produced
    results are added to `warnings` when a dict is given.
    """
    from .rfem_model import RfemRunner

    errors = {}
    todo = [c for c in cases if c.is_sized]
    # Validate every case locally before opening RFEM (no billable requests).
    for case in list(todo):
        try:
            build_case_geometry(case, config)
        except Exception as exc:
            errors[case.id] = f"geometry: {exc}"
            todo.remove(case)

    def solve_all(r):
        for i, case in enumerate(todo):
            progress(i, len(todo), f"RFEM case {case.id}")
            try:
                r.run_case(case)
            except Exception as exc:
                errors[case.id] = f"rfem: {exc}"
        if warnings is not None:
            warnings.update(getattr(r, "messages", {}))

    if todo:
        if runner is not None:
            solve_all(runner)
        else:
            with RfemRunner(config) as r:
                solve_all(r)
    progress(len(todo), len(todo), "RFEM done")
    return errors


def run_batch(cases: list[Case], config: Config, size: bool = True,
              rfem: bool = True, progress: Progress = _noop) -> BatchResult:
    start = time.time()
    batch = BatchResult(cases=cases)
    if size:
        batch.errors.update(run_sizing(cases, config, progress))
    if rfem:
        batch.errors.update(run_rfem(cases, config, progress,
                                     warnings=batch.warnings))
    batch.checks = [check_case(c, config) for c in cases]
    batch.seconds = time.time() - start
    return batch
