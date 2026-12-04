"""Plot a case's RFEM geometry for checking before anything is sent to RFEM."""

from __future__ import annotations

from .cases import Case
from .config import Config
from .geometry import build_case_geometry, surface_polygon


def plot_case(case: Case, config: Config, show_numbers: bool = False):
    """Return a matplotlib Figure of the ambient and fire panels."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon

    geom = build_case_geometry(case, config)
    fig, ax = plt.subplots(figsize=(10, 7))
    for surface in geom.surfaces:
        pts = surface_polygon(geom, surface)
        is_plate = surface["support"] is not None
        is_fire = surface["no"] in geom.fire_surfaces
        face = "#d1495b" if is_plate else ("#f4a259" if is_fire else "#8cb369")
        ax.add_patch(Polygon(pts, closed=True, facecolor=face,
                             edgecolor="#333333", linewidth=0.8,
                             alpha=0.9 if is_plate else 0.35))
        if show_numbers:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            ax.annotate(f"S{surface['no']}\nt{surface['thickness']}", (cx, cy),
                        ha="center", va="center", fontsize=7)
    if show_numbers:
        for no, (x, y) in enumerate(geom.nodes, 1):
            ax.annotate(str(no), (x, y), fontsize=5, color="#1d3557")
    xs = [p[0] for p in geom.nodes]
    ys = [p[1] for p in geom.nodes]
    ax.set_xlim(min(xs) - 0.5, max(xs) + 0.5)
    ax.set_ylim(min(ys) - 0.5, max(ys) + 0.5)
    ax.set_aspect("equal")
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ambient_t = geom.surfaces[0]["thickness"]
    fire_t = geom.surfaces[geom.fire_surfaces[0] - 1]["thickness"]
    ax.set_title(
        f"Case {case.id}: {case.layout} span, bays "
        f"{' + '.join(f'{x:g}' for x in geom.spans)} x {geom.B:g} m, {case.plies}-ply, "
        f"baseplate {case.baseplate_mm:g} mm\n"
        f"green = ambient (thickness {ambient_t}), orange = fire {case.fire_min} min "
        f"(thickness {fire_t}), red = supported baseplates")
    fig.tight_layout()
    return fig
