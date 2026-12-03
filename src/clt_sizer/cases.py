"""Design cases: one row of the "Cleaned" sheet = one panel to size and model."""

from __future__ import annotations

import csv
import math
from dataclasses import asdict, dataclass, fields
from itertools import product
from pathlib import Path

# Column layout of the "Cleaned" sheet in "Point support - Macro.xlsm".
CLEANED_SHEET = "Cleaned"
CLEANED_FIRST_ROW = 4
COLUMNS = {
    "id": "A", "short_m": "B", "long_m": "C", "sdl_kpa": "D", "live_kpa": "E",
    "fire_min": "F",
    # written by baseplate sizing (the VBA macro)
    "baseplate_mm": "H", "vp_util": "I", "vp_fire_util": "J", "plies": "K",
    "rating": "Q", "mr_x": "R", "mr_y": "S", "mr_x_fire": "T", "mr_y_fire": "U",
    # written by RFEM analysis
    "mx_f": "V", "my_f": "W", "mx_fire_f": "X", "my_fire_f": "Y",
    "defl_long_term_mm": "Z", "defl_creep_mm": "AA",
}
SIZING_FIELDS = ("baseplate_mm", "vp_util", "vp_fire_util", "plies", "rating",
                 "mr_x", "mr_y", "mr_x_fire", "mr_y_fire")
RFEM_FIELDS = ("mx_f", "my_f", "mx_fire_f", "my_fire_f",
               "defl_long_term_mm", "defl_creep_mm")


@dataclass
class Case:
    id: str
    short_m: float
    long_m: float
    sdl_kpa: float
    live_kpa: float
    fire_min: int
    # From baseplate sizing
    baseplate_mm: float | None = None
    plies: int | None = None
    vp_util: float | None = None
    vp_fire_util: float | None = None
    rating: str | None = None
    mr_x: float | None = None
    mr_y: float | None = None
    mr_x_fire: float | None = None
    mr_y_fire: float | None = None
    # From RFEM (signed values at the absolute maximum)
    mx_f: float | None = None
    my_f: float | None = None
    mx_fire_f: float | None = None
    my_fire_f: float | None = None
    defl_long_term_mm: float | None = None
    defl_creep_mm: float | None = None
    sizing_failed: bool = False

    @property
    def kd(self) -> float:
        """Load duration factor, same formula as column G of "Cleaned"."""
        if self.live_kpa and self.sdl_kpa / self.live_kpa >= 1:
            return max(1 - 0.5 * math.log10(self.sdl_kpa / self.live_kpa), 0.65)
        return 1.0

    @property
    def is_sized(self) -> bool:
        return (not self.sizing_failed and self.baseplate_mm is not None
                and self.plies is not None)


def format_id(value) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value).strip()


def _num(value, cast=float):
    if value is None or value == "":
        return None
    try:
        if math.isnan(float(value)):   # pandas fills blanks with NaN
            return None
        return cast(value)
    except (TypeError, ValueError):
        return None


def case_from_mapping(row: dict) -> Case:
    """Build a case from a dict keyed by Case field names (CSV, UI table)."""
    kwargs = {}
    for f in fields(Case):
        if f.name not in row:
            continue
        value = row[f.name]
        if f.name == "id":
            kwargs["id"] = format_id(value)
        elif f.name in ("fire_min", "plies"):
            kwargs[f.name] = _num(value, lambda v: int(float(v)))
        elif f.name == "rating":
            kwargs[f.name] = (None if value in (None, "") or value != value
                              else str(value))
        elif f.name == "sizing_failed":
            kwargs[f.name] = str(value).strip().lower() in ("1", "true", "yes")
        else:
            kwargs[f.name] = _num(value)
    for required in ("short_m", "long_m", "sdl_kpa", "live_kpa"):
        if kwargs.get(required) is None:
            raise ValueError(f"Case {kwargs.get('id')!r}: missing {required}")
    kwargs["fire_min"] = kwargs.get("fire_min") or 0
    return Case(**kwargs)


def read_cases_from_workbook(path: str | Path, sheet: str = CLEANED_SHEET,
                             first_row: int = CLEANED_FIRST_ROW) -> list[Case]:
    """Read cases from the "Cleaned" sheet (cached values, formulas not needed)."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True, keep_links=False)
    try:
        ws = wb[sheet]
        cases = []
        for row in ws.iter_rows(min_row=first_row, values_only=False):
            cells = {c.column_letter: c.value for c in row
                     if hasattr(c, "column_letter")}
            if cells.get("A") in (None, ""):
                break
            data = {name: cells.get(col) for name, col in COLUMNS.items()}
            sizing_failed = str(data.get("baseplate_mm")).strip().upper() == "FAIL"
            if sizing_failed:
                data["baseplate_mm"] = None
            case = case_from_mapping(data)
            case.sizing_failed = sizing_failed
            cases.append(case)
        return cases
    finally:
        wb.close()


def read_cases_csv(path: str | Path) -> list[Case]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [case_from_mapping(row) for row in csv.DictReader(fh)]


def read_cases(path: str | Path, sheet: str = CLEANED_SHEET) -> list[Case]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        return read_cases_csv(path)
    return read_cases_from_workbook(path, sheet=sheet)


def write_cases_csv(cases: list[Case], path: str | Path) -> None:
    names = [f.name for f in fields(Case)]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=names)
        writer.writeheader()
        for case in cases:
            writer.writerow({k: ("" if v is None else v) for k, v in asdict(case).items()})


def generate_cases(spans: list[tuple[float, float]], sdl_kpa: list[float],
                   live_kpa: list[float], fire_min: list[int]) -> list[Case]:
    """Build the case matrix the way "Cleaned" is laid out.

    One group per (span, fire rating) - numbered 1, 2, 3 ... - and inside each
    group one case per (live, SDL) pair, e.g. 1.1, 1.2, 1.3, 1.4.
    """
    cases = []
    group = 0
    for (short, long), fire in product(spans, fire_min):
        group += 1
        for sub, (live, sdl) in enumerate(product(live_kpa, sdl_kpa), 1):
            if short > long:
                short, long = long, short
            cases.append(Case(id=f"{group}.{sub}", short_m=float(short),
                              long_m=float(long), sdl_kpa=float(sdl),
                              live_kpa=float(live), fire_min=int(fire)))
    return cases
