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
# Second-bay deflections exist only for double spans with unequal bays and
# have no column in "Cleaned" (they are in the results workbook).
BAY2_FIELDS = ("defl_long_term_2_mm", "defl_creep_2_mm")
LAYOUTS = ("double", "single")
# What a case's results depend on: change one and the results are stale.
INPUT_FIELDS = ("short_m", "long_m", "sdl_kpa", "live_kpa", "fire_min", "layout",
                "span2_m", "rating")


@dataclass
class Case:
    id: str
    short_m: float
    long_m: float
    sdl_kpa: float
    live_kpa: float
    fire_min: int
    # "double": 6 columns, bays long_m and span2_m (blank = long_m);
    # "single": 4 corner columns, one short_m x long_m bay.
    layout: str = "double"
    span2_m: float | None = None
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
    # Bay 2 when the bays differ (then the two fields above are bay 1)
    defl_long_term_2_mm: float | None = None
    defl_creep_2_mm: float | None = None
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


def clear_results(case: "Case") -> None:
    """Forget sizing and RFEM results (the grade, an input, is kept)."""
    for name in SIZING_FIELDS + RFEM_FIELDS + BAY2_FIELDS:
        if name != "rating":
            setattr(case, name, None)
    case.sizing_failed = False


def refresh_changed(old: list["Case"], new: list["Case"]) -> list[str]:
    """Clear results of cases in `new` whose inputs differ from `old` (by id).

    Returns the ids that were cleared, so they are re-sized and re-run.
    """
    before = {c.id: c for c in old}
    cleared = []
    for case in new:
        prev = before.get(case.id)
        if prev is not None and any(getattr(prev, f) != getattr(case, f)
                                    for f in INPUT_FIELDS):
            clear_results(case)
            cleared.append(case.id)
    return cleared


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
        elif f.name == "layout":
            text = "" if value is None or value != value else str(value).strip().lower()
            kwargs["layout"] = text or "double"
        elif f.name == "rating":
            text = "" if value is None or value != value else str(value).strip()
            kwargs[f.name] = text.upper() or None
        elif f.name == "sizing_failed":
            kwargs[f.name] = str(value).strip().lower() in ("1", "true", "yes")
        else:
            kwargs[f.name] = _num(value)
    for required in ("short_m", "long_m", "sdl_kpa", "live_kpa"):
        if kwargs.get(required) is None:
            raise ValueError(f"Case {kwargs.get('id')!r}: missing {required}")
    kwargs["fire_min"] = kwargs.get("fire_min") or 0
    layout = kwargs.get("layout", "double")
    if layout not in LAYOUTS:
        raise ValueError(f"Case {kwargs.get('id')!r}: layout must be 'single' or "
                         f"'double', not {layout!r}")
    if layout == "single":
        kwargs["span2_m"] = None
    elif kwargs.get("span2_m") is not None and kwargs["span2_m"] <= 0:
        raise ValueError(f"Case {kwargs.get('id')!r}: span2_m must be > 0")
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


def generate_cases(spans: list[tuple[float, ...]], sdl_kpa: list[float],
                   live_kpa: list[float], fire_min: list[int],
                   layouts: list[str] = ("double",),
                   ratings: list[str | None] = (None,)) -> list[Case]:
    """Build the case matrix the way "Cleaned" is laid out.

    `spans` holds (short, long) bays, or (short, long, long2) for a double span
    whose second bay is long2 (middle columns moved off centre). `ratings` are
    CLT grades such as "E1" or "V2" (None = the config default). One group per
    (grade, layout, span, fire rating) - numbered 1, 2, 3 ... - and inside each group
    one case per (live, SDL) pair, e.g. 1.1, 1.2, 1.3, 1.4. Unequal spans are
    only used for double-span layouts.
    """
    cases = []
    group = 0
    for rating, layout in product(ratings or (None,), layouts):
        if layout not in LAYOUTS:
            raise ValueError(f"layout must be 'single' or 'double', not {layout!r}")
        rating = str(rating).strip().upper() if rating else None
        for span, fire in product(spans, fire_min):
            short, long, *rest = (float(v) for v in span)
            span2 = rest[0] if rest else None
            if layout == "single" and span2 is not None:
                continue
            if span2 is None and short > long:
                short, long = long, short
            group += 1
            for sub, (live, sdl) in enumerate(product(live_kpa, sdl_kpa), 1):
                cases.append(Case(id=f"{group}.{sub}", short_m=short, long_m=long,
                                  sdl_kpa=float(sdl), live_kpa=float(live),
                                  fire_min=int(fire), layout=layout, span2_m=span2,
                                  rating=rating))
    return cases


def parse_span(text: str) -> tuple[float, ...]:
    """'3x4.5' -> (3, 4.5); '3x4.5+3.5' -> (3, 4.5, 3.5) (second bay 3.5 m)."""
    short, rest = text.strip().lower().split("x")
    bays = rest.split("+")
    if len(bays) > 2:
        raise ValueError(f"{text!r}: at most two bays (e.g. 3x4.5+3.5)")
    return (float(short), *(float(b) for b in bays))
