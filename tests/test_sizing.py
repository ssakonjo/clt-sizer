import re

from clt_sizer.cases import Case
from clt_sizer.config import Config
from clt_sizer.sizing import size_case


class FakeSheet:
    """Stands in for the CSA O86 workbook: Vp util falls with plies and plate size."""

    def __init__(self, capacity=lambda plies, bp, frr: 600 / (plies * bp)):
        self.cells = {}
        self.capacity = capacity
        self.calcs = 0

    def _cells(self, ref):
        m = re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", ref)
        col, r1, _, r2 = m.groups()
        return [f"{col}{r}" for r in range(int(r1), int(r2 or r1) + 1)]

    def set(self, ref, value):
        for c in self._cells(ref):
            self.cells[c] = value

    def clear(self, ref):
        for c in self._cells(ref):
            self.cells.pop(c, None)

    def get(self, ref):
        return self.cells.get(ref)

    def calculate(self):
        self.calcs += 1
        plies = sum(1 for r in range(15, 26) if self.cells.get(f"B{r}") is not None)
        bp = self.cells["C56"]
        frr = self.cells["F11"]
        util = self.capacity(plies, bp, frr)
        self.cells.update({
            "C11": plies,
            "F49": util,
            "F51": 0 if frr == 0 else util,
            "C38": plies * 20.0, "I38": plies * 3.0,
            "C134": plies * 14.0 if frr else 0, "I134": plies * 2.0 if frr else 0,
        })


def test_first_passing_ply_and_baseplate_like_the_macro():
    case = Case("1.1", 3, 4.5, 2.5, 1.9, 60)
    sheet = FakeSheet()   # util = 600 / (plies * bp): 5-ply needs bp >= 120 -> 200
    # 3-ply: 600/(3*200)=1.0 -> passes at 200 (<= 1)
    result = size_case(sheet, case, Config())
    assert result.passed and (result.plies, result.baseplate_mm) == (3, 200)
    assert case.plies == 3 and case.baseplate_mm == 200
    assert case.mr_x == 60.0 and case.mr_y_fire == 6.0 and case.rating == "E1"
    # inputs written exactly like the VBA macro
    assert sheet.cells["C44"] == 4.5 and sheet.cells["C45"] == 3
    assert sheet.cells["C48"] == 1.25 * 2.5 + 1.5 * 1.9
    assert sheet.cells["C50"] == 2.5 + 1.9
    assert sheet.cells["M29"] == case.kd and sheet.cells["I56"] == 200


def test_tries_plates_before_adding_plies():
    case = Case("1.1", 3, 4.5, 2.5, 1.9, 0)
    sheet = FakeSheet(lambda plies, bp, frr: 1500 / (plies * bp))
    result = size_case(sheet, case, Config())
    # 3-ply: needs bp >= 500 -> no. 5-ply: bp >= 300.
    assert (result.plies, result.baseplate_mm, result.trials) == (5, 300, 5 + 3)


def test_nothing_passes_marks_fail_and_clears_stale_values():
    case = Case("1.1", 3, 4.5, 2.5, 1.9, 60, baseplate_mm=250, plies=7, mr_x=99.0)
    sheet = FakeSheet(lambda plies, bp, frr: "#VALUE!" if plies else 0)
    result = size_case(sheet, case, Config())
    assert not result.passed and result.trials == 20
    assert case.sizing_failed and case.baseplate_mm is None and case.mr_x is None
