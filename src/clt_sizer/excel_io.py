"""Excel output: a standalone results workbook and write-back to "Cleaned"."""

from __future__ import annotations

import os
from pathlib import Path

from .cases import CLEANED_FIRST_ROW, CLEANED_SHEET, COLUMNS, Case, format_id
from .results import CheckResult

REPORT_COLUMNS = [
    ("ID", lambda c, r: c.id),
    ("Short (m)", lambda c, r: c.short_m),
    ("Layout", lambda c, r: c.layout),
    ("Grade", lambda c, r: c.rating),
    ("Long (m)", lambda c, r: c.long_m),
    ("Bay 2 (m)", lambda c, r: (c.span2_m or c.long_m) if c.layout == "double" else None),
    ("SDL (kPa)", lambda c, r: c.sdl_kpa),
    ("Live (kPa)", lambda c, r: c.live_kpa),
    ("Char (min)", lambda c, r: c.fire_min),
    ("Kd", lambda c, r: round(c.kd, 3)),
    ("Baseplate (mm)", lambda c, r: "FAIL" if c.sizing_failed else c.baseplate_mm),
    ("Plies", lambda c, r: c.plies),
    ("Vp util", lambda c, r: c.vp_util),
    ("Vp,fire util", lambda c, r: c.vp_fire_util),
    ("Mx,r (kNm)", lambda c, r: c.mr_x),
    ("My,r (kNm)", lambda c, r: c.mr_y),
    ("Mx,fire,r (kNm)", lambda c, r: c.mr_x_fire),
    ("My,fire,r (kNm)", lambda c, r: c.mr_y_fire),
    ("Mx,f (kNm/m)", lambda c, r: c.mx_f),
    ("My,f (kNm/m)", lambda c, r: c.my_f),
    ("Mx,fire,f (kNm/m)", lambda c, r: c.mx_fire_f),
    ("My,fire,f (kNm/m)", lambda c, r: c.my_fire_f),
    ("Long-term defl (mm)", lambda c, r: c.defl_long_term_mm),
    ("Creep defl (mm)", lambda c, r: c.defl_creep_mm),
    ("Bay 2 long-term defl (mm)", lambda c, r: c.defl_long_term_2_mm),
    ("Bay 2 creep defl (mm)", lambda c, r: c.defl_creep_2_mm),
    ("Mx util", lambda c, r: r.mx_util),
    ("My util", lambda c, r: r.my_util),
    ("Mx,fire util", lambda c, r: r.mx_fire_util),
    ("My,fire util", lambda c, r: r.my_fire_util),
    ("Long-term L/x", lambda c, r: r.long_term_ratio),
    ("Creep L/x", lambda c, r: r.creep_ratio),
    ("Status", lambda c, r: r.status),
    ("Notes", lambda c, r: "; ".join(r.failures)),
]


def results_rows(cases: list[Case], checks: list[CheckResult],
                 errors: dict[str, str] | None = None,
                 warnings: dict[str, str] | None = None):
    errors = errors or {}
    warnings = warnings or {}
    header = [name for name, _ in REPORT_COLUMNS]
    rows = []
    for case, check in zip(cases, checks):
        row = []
        for name, getter in REPORT_COLUMNS:
            value = getter(case, check)
            if isinstance(value, float):
                value = round(value, 4)
            row.append(value)
        if case.id in errors:
            row[-2] = "ERROR"
            row[-1] = errors[case.id]
        elif case.id in warnings:
            note = "RFEM reported warnings (see the 'RFEM messages' sheet)"
            row[-1] = f"{row[-1]}; {note}" if row[-1] else note
        rows.append(row)
    return header, rows


def write_results_workbook(path: str | Path, cases, checks, errors=None,
                           warnings=None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    header, rows = results_rows(cases, checks, errors, warnings)
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.append(header)
    for row in rows:
        ws.append(row)

    bold = Font(bold=True)
    for cell in ws[1]:
        cell.font = bold
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "B2"
    fills = {"PASS": "C6EFCE", "FAIL": "FFC7CE", "ERROR": "FFC7CE", "INCOMPLETE": "FFEB9C"}
    status_col = header.index("Status") + 1
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(row=r, column=status_col)
        colour = fills.get(cell.value)
        if colour:
            cell.fill = PatternFill("solid", start_color=colour, end_color=colour)
    for i, name in enumerate(header, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(10, min(len(name) + 2, 40))
    if warnings or errors:
        log = wb.create_sheet("RFEM messages")
        log.append(["ID", "Kind", "Message"])
        for cell in log[1]:
            cell.font = bold
        for kind, source in (("ERROR", errors or {}), ("WARNING", warnings or {})):
            for case_id, text in source.items():
                for line in str(text).splitlines() or [""]:
                    log.append([case_id, kind, line])
        log.column_dimensions["C"].width = 140

    if isinstance(path, str):
        path = Path(path)
    wb.save(path)   # a path or a file-like object
    return path


def _connect_workbook(excel_path: str | Path):
    """Return the exact workbook, open in desktop Excel (opened if needed)."""
    import xlwings as xw

    target = Path(excel_path)
    if not target.is_file():
        raise FileNotFoundError(f"Excel workbook not found: {target}")
    for app in xw.apps:
        for book in app.books:
            try:
                if os.path.samefile(book.fullname, str(target)):
                    return book
            except (OSError, ValueError):
                continue
    book = xw.Book(str(target))
    if not os.path.samefile(book.fullname, str(target)):
        raise RuntimeError(f"Opened the wrong workbook: {book.fullname}")
    return book


def write_back_to_cleaned(excel_path: str | Path, cases: list[Case],
                          fields_to_write: tuple[str, ...], sheet: str = CLEANED_SHEET,
                          first_row: int = CLEANED_FIRST_ROW) -> int:
    """Write case fields into the "Cleaned" sheet through desktop Excel.

    Rows are matched by the ID in column A (never by position). Formulas and
    VBA in the .xlsm are left as they are. Returns the number of rows written.
    """
    book = _connect_workbook(excel_path)
    ws = book.sheets[sheet]
    last = ws.range(f"A{first_row}").end("down").row
    ids = ws.range(f"A{first_row}:A{last}").value
    if not isinstance(ids, list):
        ids = [ids]
    row_of = {format_id(v): first_row + i for i, v in enumerate(ids) if v is not None}

    written = 0
    for case in cases:
        row = row_of.get(case.id)
        if row is None:
            continue
        for name in fields_to_write:
            value = getattr(case, name)
            if name == "baseplate_mm" and case.sizing_failed:
                value = "FAIL"
            ws.range(f"{COLUMNS[name]}{row}").value = value
        written += 1
    book.save()
    return written
