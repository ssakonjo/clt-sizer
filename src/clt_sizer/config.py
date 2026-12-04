"""Settings for a run, loaded from a TOML file.

Every number that refers to an object already present in the RFEM template
model (thickness numbers, support number, load cases, combinations) lives here
so the template can change without touching code.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


@dataclass
class TemplateConfig:
    """Objects that must already exist in the RFEM template model (.rf6)."""

    model_path: str = ""
    surface_support_no: int = 1
    mesh_refinement_no: int | None = 1
    # Multilayer thickness number in the template, by ply count (ambient).
    normal_thickness: dict[int, int] = field(
        default_factory=lambda: {5: 1, 7: 2, 9: 3})
    # Residual (charred) thickness number, by (plies, minutes of char).
    fire_thickness: dict[tuple[int, int], int] = field(
        default_factory=lambda: {
            (5, 40): 4, (5, 60): 5,
            (7, 40): 6, (7, 60): 7, (7, 120): 8,
            (9, 40): 9, (9, 60): 10, (9, 120): 11,
        })
    sdl_load_case: int = 2
    live_load_case: int = 3
    uls_combination: int = 1        # CO1: ambient ULS -> m_x, m_y
    fire_combination: int = 2       # CO2: fire -> m_x, m_y on the fire panel
    long_term_combination: int = 3  # CO3: long-term deflection u_z
    creep_combination: int = 4      # CO4: creep deflection u_z
    # Thickness numbers for other grades (the ones above are sizing.rating):
    # grade -> {"normal_thickness": {plies: no}, "fire_thickness": {(plies, min): no}}
    grades: dict[str, dict] = field(default_factory=dict)


@dataclass
class GeometryConfig:
    """How a case is turned into a panel in RFEM (units: metres)."""

    # The panel is two bays in a row: length = 2 x bay length.
    # "long": the double span runs along the long bay direction (matches the
    # sizing workbook: l1 = l2 = long, w = short).
    double_span_direction: str = "long"
    y_offset: float = 2.0      # gap between global X axis and the ambient panel
    fire_gap: float = 6.0      # clear gap between ambient and fire panels


@dataclass
class SizingConfig:
    """Baseplate/ply sizing to CSA O86 (punching shear).

    backend "builtin" (default) is the Python calculation in o86.py, checked
    against the TIM workbook; "excel" drives the workbook itself through
    desktop Excel like the VBA macro did (double spans only).
    """

    backend: str = "builtin"
    # Built-in calculation: True copies the single-span sheet's missing
    # layer-6 fire formula (cell C20, an old workbook bug); False (default)
    # is the corrected calculation, = the workbook with C20 filled in.
    single_span_layer6_fire_gap: bool = False
    workbook_path: str = ""
    sheet: str = "Full panel- double span"
    plies: list[int] = field(default_factory=lambda: [3, 5, 7, 9])
    baseplates_mm: list[int] = field(default_factory=lambda: [200, 250, 300, 350, 400])
    layer_thickness_mm: float = 35.0
    uls_dead_factor: float = 1.25
    uls_live_factor: float = 1.5
    fire_dead_factor: float = 1.0
    fire_live_factor: float = 1.0
    # Grade used when a case gives none; also the layup of the Excel workbook
    # and of the template's plain thickness numbers.
    rating: str = "E1"
    # Extra grades: name -> [major grade, minor grade] (names as in MatlTables)
    ratings: dict[str, list[str]] = field(default_factory=dict)
    excel_visible: bool = False


@dataclass
class ChecksConfig:
    long_term_limit: float = 240.0   # L/240 on bay diagonal
    creep_limit: float = 180.0       # L/180 on bay diagonal
    max_utilisation: float = 1.0


@dataclass
class RfemConfig:
    api_key_name: str | None = None
    url: str = "127.0.0.1"
    port: int = 9000
    # If set, each solved model is saved here as <case id>.rf6 for review.
    save_models_dir: str = ""


@dataclass
class Config:
    template: TemplateConfig = field(default_factory=TemplateConfig)
    geometry: GeometryConfig = field(default_factory=GeometryConfig)
    sizing: SizingConfig = field(default_factory=SizingConfig)
    checks: ChecksConfig = field(default_factory=ChecksConfig)
    rfem: RfemConfig = field(default_factory=RfemConfig)


def _parse_fire_key(key: str) -> tuple[int, int]:
    # TOML keys look like "7x60" (plies x minutes)
    plies, minutes = key.lower().split("x")
    return int(plies), int(minutes)


def _apply(obj: Any, data: dict[str, Any], where: str) -> None:
    known = {f.name for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"Unknown setting '{where}.{key}'")
        current = getattr(obj, key)
        if is_dataclass(current):
            _apply(current, value, f"{where}.{key}")
        elif key == "normal_thickness":
            setattr(obj, key, {int(k): int(v) for k, v in value.items()})
        elif key == "fire_thickness":
            setattr(obj, key, {_parse_fire_key(k): int(v) for k, v in value.items()})
        elif key == "grades":
            setattr(obj, key, {
                str(g).upper(): {
                    "normal_thickness": {int(k): int(v) for k, v in
                                         spec.get("normal_thickness", {}).items()},
                    "fire_thickness": {_parse_fire_key(k): int(v) for k, v in
                                       spec.get("fire_thickness", {}).items()}}
                for g, spec in value.items()})
        elif key == "ratings":
            setattr(obj, key, {str(k).upper(): list(v) for k, v in value.items()})
        else:
            setattr(obj, key, value)


def load_config(path: str | Path | None = None) -> Config:
    config = Config()
    if path:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        _apply(config, data, "config")
    if config.sizing.backend not in ("builtin", "excel"):
        raise ValueError("sizing.backend must be 'builtin' or 'excel'")
    if config.geometry.double_span_direction not in ("long", "short"):
        raise ValueError("geometry.double_span_direction must be 'long' or 'short'")
    return config
