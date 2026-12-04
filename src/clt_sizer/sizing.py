"""Baseplate and ply sizing: Python port of the ``CheckBaseplates`` VBA macro.

For each case, try ply counts (3, 5, 7, 9) and, for each, square baseplates
(200 to 400 mm). Write the trial into the CSA O86 workbook
("TIM_CAN_SI_CLTPanelDesign_CSAO86-24", sheet "Full panel- double span"),
recalculate, and keep the first combination where the punching shear
utilisation (F49) and fire punching shear utilisation (F51) are both <= 1.

The workbook does the engineering; this module only drives it, exactly like
the macro did, through the cell addresses below.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .cases import Case
from .config import Config

# Cell map of the "Full panel- double span" sheet (same as the VBA macro).
LAYER_FIRST_ROW = 15          # B15:B25 = layer thicknesses
LAYER_LAST_ROW = 25
CELL_BASEPLATE_STRONG = "C56"
CELL_BASEPLATE_WEAK = "I56"
CELL_SPAN_L1 = "C44"          # long direction, bay 1
CELL_SPAN_W1 = "C45"          # short direction, bay 1
CELL_SPAN_L2 = "C46"
CELL_SPAN_W2 = "C47"
CELL_ULS_LOAD = "C48"         # total factored load, kPa
CELL_FIRE_LOAD = "C50"        # fire load, kPa
CELL_FRR = "F11"              # fire resistance, minutes
CELL_KD = "M29"
OUT_VP_UTIL = "F49"
OUT_VP_FIRE_UTIL = "F51"
OUT_PLIES = "C11"
OUT_MR_Y = "C38"              # strong-axis moment resistance
OUT_MR_X = "I38"              # weak-axis moment resistance
OUT_MR_Y_FIRE = "C134"
OUT_MR_X_FIRE = "I134"


class DesignSheet(Protocol):
    def set(self, cell: str, value) -> None: ...
    def get(self, cell: str): ...
    def clear(self, cell_range: str) -> None: ...
    def calculate(self) -> None: ...


@dataclass
class SizingResult:
    passed: bool
    plies: int | None = None
    baseplate_mm: int | None = None
    vp_util: float | None = None
    vp_fire_util: float | None = None
    trials: int = 0


def _as_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("inf")   # #VALUE!, blank, text -> treat as failing


def size_case(sheet: DesignSheet, case: Case, config: Config) -> SizingResult:
    s = config.sizing
    if case.layout != "double":
        raise ValueError(f"Case {case.id}: the Excel sizing drives the double-span "
                         "sheet only; size single spans with the built-in calculation")
    if case.rating and case.rating.strip().upper() != s.rating.upper():
        raise ValueError(f"Case {case.id}: grade {case.rating} - the Excel sizing uses the "
                         f"workbook's own layup ({s.rating}); use the built-in calculation "
                         "for other grades")
    span2 = case.span2_m or case.long_m
    trials = 0
    for plies in s.plies:
        if plies > LAYER_LAST_ROW - LAYER_FIRST_ROW + 1:
            raise ValueError(f"{plies} plies exceed the workbook's 11 layers")
        sheet.clear(f"B{LAYER_FIRST_ROW}:B{LAYER_LAST_ROW}")
        sheet.set(f"B{LAYER_FIRST_ROW}:B{LAYER_FIRST_ROW + plies - 1}",
                  s.layer_thickness_mm)
        for bp in s.baseplates_mm:
            trials += 1
            sheet.set(CELL_BASEPLATE_STRONG, bp)
            sheet.set(CELL_BASEPLATE_WEAK, bp)
            sheet.set(CELL_SPAN_L1, case.long_m)
            sheet.set(CELL_SPAN_W1, case.short_m)
            sheet.set(CELL_SPAN_L2, span2)
            sheet.set(CELL_SPAN_W2, case.short_m)
            sheet.set(CELL_ULS_LOAD, s.uls_dead_factor * case.sdl_kpa
                      + s.uls_live_factor * case.live_kpa)
            sheet.set(CELL_FIRE_LOAD, s.fire_dead_factor * case.sdl_kpa
                      + s.fire_live_factor * case.live_kpa)
            sheet.set(CELL_FRR, case.fire_min)
            sheet.set(CELL_KD, case.kd)
            sheet.calculate()

            vp = _as_float(sheet.get(OUT_VP_UTIL))
            vp_fire = _as_float(sheet.get(OUT_VP_FIRE_UTIL))
            if vp <= 1 and vp_fire <= 1:
                case.baseplate_mm = bp
                case.vp_util = vp
                case.vp_fire_util = vp_fire
                case.plies = int(_as_float(sheet.get(OUT_PLIES)))
                case.rating = s.rating
                case.mr_x = _as_float(sheet.get(OUT_MR_Y))       # Mx,r (strong)
                case.mr_y = _as_float(sheet.get(OUT_MR_X))       # My,r (weak)
                case.mr_x_fire = _as_float(sheet.get(OUT_MR_Y_FIRE))
                case.mr_y_fire = _as_float(sheet.get(OUT_MR_X_FIRE))
                case.sizing_failed = False
                return SizingResult(True, case.plies, bp, vp, vp_fire, trials)

    # Nothing passed: clear everything so stale numbers cannot be reused.
    case.sizing_failed = True
    for name in ("baseplate_mm", "plies", "vp_util", "vp_fire_util", "rating",
                 "mr_x", "mr_y", "mr_x_fire", "mr_y_fire"):
        setattr(case, name, None)
    return SizingResult(False, trials=trials)


class XlwingsDesignSheet:
    """The sizing workbook opened in desktop Excel through xlwings.

    Opens its own hidden Excel instance and never saves the workbook, so the
    engineer's copy is left untouched.
    """

    def __init__(self, workbook_path: str, sheet: str, visible: bool = False):
        import xlwings as xw

        self._app = xw.App(visible=visible, add_book=False)
        self._app.display_alerts = False
        self._app.screen_updating = False
        self._book = self._app.books.open(workbook_path, update_links=False,
                                          read_only=True)
        self._sheet = self._book.sheets[sheet]
        self._app.calculation = "manual"

    def set(self, cell, value):
        self._sheet.range(cell).value = value

    def get(self, cell):
        return self._sheet.range(cell).value

    def clear(self, cell_range):
        self._sheet.range(cell_range).clear_contents()

    def calculate(self):
        self._sheet.api.Calculate()

    def close(self):
        try:
            self._book.close()
        finally:
            self._app.quit()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def open_design_sheet(config: Config) -> XlwingsDesignSheet:
    if not config.sizing.workbook_path:
        raise ValueError("Set sizing.workbook_path to the CSA O86 CLT design workbook")
    return XlwingsDesignSheet(config.sizing.workbook_path, config.sizing.sheet,
                              visible=config.sizing.excel_visible)
