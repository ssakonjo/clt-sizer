"""Governing RFEM results and the design checks done in the "Cleaned" sheet."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .cases import Case
from .config import Config
from .geometry import bay_sizes


@dataclass
class ResultSpec:
    combination: int
    panel: str          # "ambient" or "fire"
    kind: str           # "moment" or "deflection"
    components: tuple[str, ...]
    # Case fields the values go to: one per component (moments) or one per
    # bay (deflections).
    targets: tuple[str, ...]


def result_specs(config: Config) -> list[ResultSpec]:
    t = config.template
    return [
        ResultSpec(t.uls_combination, "ambient", "moment", ("m_x", "m_y"), ("mx_f", "my_f")),
        ResultSpec(t.fire_combination, "fire", "moment", ("m_x", "m_y"), ("mx_fire_f", "my_fire_f")),
        ResultSpec(t.long_term_combination, "ambient", "deflection", ("u_z",),
                   ("defl_long_term_mm", "defl_long_term_2_mm")),
        ResultSpec(t.creep_combination, "ambient", "deflection", ("u_z",),
                   ("defl_creep_mm", "defl_creep_2_mm")),
    ]


def governing_value(table, surface_ids, component: str, label: str) -> float:
    """Signed value at the absolute maximum of `component` over `surface_ids`.

    `table` is the pandas DataFrame from Application.get_result_table().
    """
    import pandas as pd

    if table is None or table.empty:
        raise ValueError(f"{label}: RFEM returned no surface results")
    for column in ("surface_no", component):
        if column not in table.columns:
            raise ValueError(f"{label}: expected column {column!r}; got {list(table.columns)}")
    rows = table.loc[pd.to_numeric(table["surface_no"], errors="coerce").isin(list(surface_ids))]
    values = pd.to_numeric(rows[component], errors="coerce").dropna()
    if values.empty:
        raise ValueError(f"{label}: no {component} results on surfaces {list(surface_ids)}")
    value = float(values.loc[values.abs().idxmax()])
    if not math.isfinite(value):
        raise ValueError(f"{label}: invalid {component} = {value}")
    return value


def apply_tables(case: Case, tables: dict[int, object], geom, config: Config) -> None:
    """Fill the case's RFEM fields from result tables keyed by CO number.

    `geom` is the case's PanelGeometry. Moments: governing over the whole
    panel, N*m/m -> kNm/m, kept signed. Deflections: m -> mm, absolute, per
    bay when the bays are separate surfaces (unequal double span), else one
    value for the whole panel.
    """
    for spec in result_specs(config):
        label = f"Case {case.id} CO{spec.combination}"
        table = tables.get(spec.combination)
        if spec.kind == "moment":
            surfaces = geom.ambient_surfaces if spec.panel == "ambient" else geom.fire_surfaces
            for component, target in zip(spec.components, spec.targets):
                value = governing_value(table, surfaces, component, label)
                setattr(case, target, round(value * 0.001, 4))
            continue
        bays = geom.bay_surfaces or [geom.ambient_surfaces]
        per_bay = len(bays) > 1 and bays[0] != bays[1]
        for i, target in enumerate(spec.targets):
            if i >= len(bays) or (i > 0 and not per_bay):
                setattr(case, target, None)
                continue
            # Baseplates hardly move; the bay's own surface governs.
            surfaces = bays[i] if per_bay else geom.ambient_surfaces
            value = governing_value(table, surfaces, spec.components[0],
                                    f"{label} bay {i + 1}" if per_bay else label)
            setattr(case, target, round(abs(value) * 1000.0, 4))


# --- checks ------------------------------------------------------------------

@dataclass
class CheckResult:
    case_id: str
    mx_util: float | None = None
    my_util: float | None = None
    mx_fire_util: float | None = None
    my_fire_util: float | None = None
    long_term_ratio: float | None = None    # L/x achieved (bay diagonal),
    creep_ratio: float | None = None        # worst bay
    passed: bool | None = None
    failures: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.passed is None:
            return "INCOMPLETE"
        return "PASS" if self.passed else "FAIL"


def _util(demand, capacity):
    """|demand| / capacity. Capacity 0 (e.g. no fire rating) -> 0 like IFERROR."""
    if demand is None or capacity is None:
        return None
    if capacity == 0:
        return 0.0
    return abs(demand) / capacity


def check_case(case: Case, config: Config) -> CheckResult:
    """Moment utilisation and deflection checks of the "Cleaned" sheet.

    Differences from the spreadsheet, on purpose:
    * moment utilisation uses |M_f|; the sheet divides the signed RFEM value,
      so a large hogging (negative) moment showed as a negative utilisation.
    * the creep ratio uses the bay diagonal; the sheet's column AC used
      SQRT(C^2 + D^2), i.e. the SDL column instead of the short span.

    Unequal double spans: each bay's deflection is divided by its own
    diagonal and the worse (smaller) ratio governs.
    """
    res = CheckResult(case_id=case.id)
    if case.sizing_failed:
        res.passed = False
        res.failures.append("baseplate sizing failed (no ply/baseplate passes punching shear)")
        return res

    res.mx_util = _util(case.mx_f, case.mr_x)
    res.my_util = _util(case.my_f, case.mr_y)
    if case.fire_min:
        res.mx_fire_util = _util(case.mx_fire_f, case.mr_x_fire)
        res.my_fire_util = _util(case.my_fire_f, case.mr_y_fire)
    else:
        res.mx_fire_util = res.my_fire_util = 0.0

    spans, width = bay_sizes(case, config)
    diagonals = [math.hypot(span, width) * 1000.0 for span in spans]

    def worst_ratio(*deflections):
        # Bay 2 is blank when one value covers the panel (equal bays).
        ratios = [d_mm / defl for d_mm, defl in zip(diagonals, deflections) if defl]
        return min(ratios) if ratios else None

    res.long_term_ratio = worst_ratio(case.defl_long_term_mm, case.defl_long_term_2_mm)
    res.creep_ratio = worst_ratio(case.defl_creep_mm, case.defl_creep_2_mm)

    limit = config.checks.max_utilisation
    utils = {"Mx": res.mx_util, "My": res.my_util, "Mx,fire": res.mx_fire_util,
             "My,fire": res.my_fire_util, "Vp": case.vp_util, "Vp,fire": case.vp_fire_util}
    for name, value in utils.items():
        if value is not None and value > limit:
            res.failures.append(f"{name} utilisation {value:.2f} > {limit:g}")
    for name, ratio, required in (
            ("long-term deflection", res.long_term_ratio, config.checks.long_term_limit),
            ("creep deflection", res.creep_ratio, config.checks.creep_limit)):
        if ratio is not None and ratio < required:
            res.failures.append(f"{name} L/{ratio:.0f} < L/{required:g}")

    complete = all(v is not None for v in (
        res.mx_util, res.my_util, res.long_term_ratio, res.creep_ratio))
    res.passed = False if res.failures else (True if complete else None)
    return res
