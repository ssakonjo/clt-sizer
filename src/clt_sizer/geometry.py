"""Panel geometry for RFEM: pure Python, no RFEM connection needed.

Ported from the team's ``rfem_library.py`` (R7). The panel has length L
(global X) and width B (global Y) and sits on point supports along both
long edges:

* double span: six supports, at x = 0, l1 and L = l1 + l2 (l1 = l2 gives the
  original layout with the middle columns at L/2);
* single span: four corner supports, at x = 0 and L.

Each support is a square baseplate of side 2A, clipped to the panel edge
(quarter plate at corners, half plate at mid-edges), modelled as its own
surface carrying the surface support. The rest of the panel is one surface,
or, when the two bays differ, one surface per bay (split along the middle
column line) so each bay's deflection can be read and checked on its own.

A second, identical panel (the fire panel) is placed beside the first one with
the residual (charred) thickness, so both can be solved in a single model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .cases import Case
from .config import Config

TOL = 1e-7


@dataclass
class PanelGeometry:
    nodes: list[tuple[float, float]]           # node n -> nodes[n-1], metres
    lines: list[tuple[int, int]]               # line n -> lines[n-1], node numbers
    surfaces: list[dict]                       # {'no', 'boundary_lines', 'support', 'thickness'}
    ambient_surfaces: list[int] = field(default_factory=list)
    fire_surfaces: list[int] = field(default_factory=list)
    L: float = 0.0
    B: float = 0.0
    A: float = 0.0
    spans: list[float] = field(default_factory=list)      # bay lengths along X
    # Ambient surfaces to read each bay's deflection from (same order as spans);
    # a single entry when one surface covers the whole panel.
    bay_surfaces: list[list[int]] = field(default_factory=list)


def _key(x: float, y: float) -> tuple[float, float]:
    return (round(x, 9) + 0.0, round(y, 9) + 0.0)


def _plate_rect(x, y, L, B, A, offset):
    return (max(0.0, x - A), max(-offset - B, y - A),
            min(L, x + A), min(-offset, y + A))


def column_xs(spans) -> list[float]:
    """X of each column line: 0, then the end of every bay."""
    xs = [0.0]
    for span in spans:
        xs.append(xs[-1] + span)
    return xs


def create_panel_nodes(spans, B: float, A: float, offset: float, split: bool = False):
    """Column nodes first (bottom edge left to right, top edge right to left),
    then the baseplate corners, then (if split) the ends of the bay split line.
    """
    xs = column_xs(spans)
    L = xs[-1]
    y0, y1 = -offset - B, -offset
    columns = [(x, y0) for x in xs] + [(x, y1) for x in reversed(xs)]
    nodes = [_key(*p) for p in columns]
    for x, y in columns:
        x0, ya, x1, yb = _plate_rect(x, y, L, B, A, offset)
        for point in [(x0, ya), (x1, ya), (x1, yb), (x0, yb)]:
            point = _key(*point)
            if point not in nodes:
                nodes.append(point)
    if split:
        for point in [(xs[1], y0 + A), (xs[1], y1 - A)]:
            nodes.append(_key(*point))
    return nodes


def create_panel_lines(nodes, spans, B, A, offset, split: bool = False):
    L = sum(spans)
    n_cols = 2 * len(column_xs(spans))
    lines: list[tuple[int, int]] = []

    def add_line(n1, n2):
        if n1 != n2 and (n1, n2) not in lines and (n2, n1) not in lines:
            lines.append((n1, n2))

    def connect_boundary(n1, n2):
        # Split the segment n1-n2 at every node lying on it.
        x1, y1 = nodes[n1 - 1]
        x2, y2 = nodes[n2 - 1]
        points = []
        for i, (x, y) in enumerate(nodes, 1):
            cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
            dot = (x - x1) * (x - x2) + (y - y1) * (y - y2)
            if abs(cross) < 1e-8 and dot <= 1e-8:
                points.append(((x - x1) ** 2 + (y - y1) ** 2, i))
        points.sort()
        for p, q in zip(points, points[1:]):
            add_line(p[1], q[1])

    # Step 1: baseplate boundaries
    for x, y in nodes[:n_cols]:
        x0, y0, x1, y1 = _plate_rect(x, y, L, B, A, offset)
        ids = [nodes.index(_key(*p)) + 1
               for p in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]
        for n1, n2 in zip(ids, ids[1:] + ids[:1]):
            connect_boundary(n1, n2)

    # Step 2: outside panel boundary (corner columns)
    half = n_cols // 2
    perimeter = [1, half, half + 1, n_cols, 1]
    for n1, n2 in zip(perimeter, perimeter[1:]):
        connect_boundary(n1, n2)

    # Step 3: line between the middle baseplates splitting the two bays
    if split:
        add_line(len(nodes) - 1, len(nodes))
    return lines


def create_panel_surfaces(nodes, lines, spans, B, A, offset, thickness_no, support_no,
                          split: bool = False):
    """Baseplates first, then the main surface (or one per bay if split).

    Returns (surfaces, bay_surfaces): bay_surfaces lists, per bay, the main
    surface number(s) its deflection is read from.
    """
    L = sum(spans)
    n_cols = 2 * len(column_xs(spans))
    y_min, y_max = -offset - B, -offset
    surfaces = []

    def close(a, b):
        return abs(a - b) < TOL

    def on_rectangle(n1, n2, x0, y0, x1, y1):
        p, q = nodes[n1 - 1], nodes[n2 - 1]
        in_y = y0 - TOL <= p[1] <= y1 + TOL and y0 - TOL <= q[1] <= y1 + TOL
        in_x = x0 - TOL <= p[0] <= x1 + TOL and x0 - TOL <= q[0] <= x1 + TOL
        return ((close(p[0], x0) and close(q[0], x0) and in_y)
                or (close(p[0], x1) and close(q[0], x1) and in_y)
                or (close(p[1], y0) and close(q[1], y0) and in_x)
                or (close(p[1], y1) and close(q[1], y1) and in_x))

    # Step 1: one baseplate surface per column
    plate_lines: set[int] = set()
    for x, y in nodes[:n_cols]:
        x0, y0, x1, y1 = _plate_rect(x, y, L, B, A, offset)
        boundary = [i for i, (n1, n2) in enumerate(lines, 1)
                    if on_rectangle(n1, n2, x0, y0, x1, y1)]
        surfaces.append({"no": len(surfaces) + 1, "boundary_lines": boundary,
                         "support": support_no, "thickness": thickness_no})
        plate_lines.update(boundary)

    # Step 2: main CLT surface = every line except the plates' outer edges
    main_lines = []
    for i, (n1, n2) in enumerate(lines, 1):
        p, q = nodes[n1 - 1], nodes[n2 - 1]
        exterior = ((close(p[0], 0) and close(q[0], 0))
                    or (close(p[0], L) and close(q[0], L))
                    or (close(p[1], y_min) and close(q[1], y_min))
                    or (close(p[1], y_max) and close(q[1], y_max)))
        if not (exterior and i in plate_lines):
            main_lines.append(i)
    if not split:
        surfaces.append({"no": len(surfaces) + 1, "boundary_lines": main_lines,
                         "support": None, "thickness": thickness_no})
        return surfaces, [[surfaces[-1]["no"]]] * len(spans)

    # Split at the middle column line x = l1: each line goes to the bay it
    # lies in; the split line bounds both.
    x_split = spans[0]
    bays = []
    for in_bay in (lambda x: x <= x_split + TOL, lambda x: x >= x_split - TOL):
        boundary = [i for i in main_lines
                    if all(in_bay(nodes[n - 1][0]) for n in lines[i - 1])]
        surfaces.append({"no": len(surfaces) + 1, "boundary_lines": boundary,
                         "support": None, "thickness": thickness_no})
        bays.append([surfaces[-1]["no"]])
    return surfaces, bays


def order_surface_lines(line_numbers, lines):
    """Return the boundary as one continuous closed loop, or raise."""
    remaining = set(line_numbers)
    if len(remaining) != len(line_numbers) or not remaining:
        raise ValueError("Surface boundary has duplicate or missing lines")
    start_line = min(remaining)
    a, b = lines[start_line - 1]
    ordered = [start_line]
    remaining.remove(start_line)
    current = b
    while remaining:
        matches = [n for n in remaining if current in lines[n - 1]]
        if len(matches) != 1:
            raise ValueError(f"Surface boundary is not one loop at node {current}")
        number = matches[0]
        u, v = lines[number - 1]
        current = v if current == u else u
        ordered.append(number)
        remaining.remove(number)
    if current != a:
        raise ValueError("Surface boundary is open")
    return ordered


def surface_polygon(geom: PanelGeometry, surface: dict) -> list[tuple[float, float]]:
    ordered = order_surface_lines(surface["boundary_lines"], geom.lines)
    a, b = geom.lines[ordered[0] - 1]
    seq, current = [a], b
    for number in ordered[1:]:
        seq.append(current)
        u, v = geom.lines[number - 1]
        current = v if current == u else u
    return [geom.nodes[n - 1] for n in seq]


def polygon_area(points) -> float:
    n = len(points)
    return 0.5 * abs(sum(points[i][0] * points[(i + 1) % n][1]
                         - points[(i + 1) % n][0] * points[i][1] for i in range(n)))


# --- case -> model geometry --------------------------------------------------

def bay_sizes(case: Case, config: Config) -> tuple[list[float], float]:
    """Return (bay lengths along X, panel width B) in metres.

    The span direction (X) is the bay's long side unless
    geometry.double_span_direction = "short". For a double span, the second
    bay is ``case.span2_m`` when given, else the same as the first.
    """
    if config.geometry.double_span_direction == "long":
        span, B = case.long_m, case.short_m
    else:
        span, B = case.short_m, case.long_m
    if case.layout == "single":
        spans = [span]
    elif case.layout == "double":
        spans = [span, case.span2_m if case.span2_m else span]
    else:
        raise ValueError(f"Case {case.id}: layout must be 'single' or 'double', "
                         f"not {case.layout!r}")
    return spans, B


def panel_layout(case: Case, config: Config) -> tuple[list[float], float, float]:
    """Return (bay lengths along X, B, A) in metres for a case."""
    if case.baseplate_mm is None:
        raise ValueError(f"Case {case.id}: no baseplate size (run sizing first)")
    spans, B = bay_sizes(case, config)
    A = case.baseplate_mm / 2000.0
    if A <= 0 or 2 * A >= min(spans + [B]):
        raise ValueError(f"Case {case.id}: baseplate {case.baseplate_mm} mm does "
                         f"not fit a {min(spans):g} x {B:g} m bay")
    return spans, B, A


def panel_dimensions(case: Case, config: Config) -> tuple[float, float, float]:
    """Return (L, B, A) in metres for a case."""
    spans, B, A = panel_layout(case, config)
    return sum(spans), B, A


def thickness_numbers(case: Case, config: Config) -> tuple[int, int]:
    """(ambient, fire) multilayer thickness numbers in the RFEM template.

    The template's thicknesses carry the lamination material, so a grade
    other than sizing.rating needs its own numbers ([template.grades.<G>]);
    otherwise the case is refused rather than modelled with the wrong
    stiffness.
    """
    plies = case.plies
    t = config.template
    rating = (case.rating or config.sizing.rating).strip().upper()
    if rating == config.sizing.rating.upper():
        normal, fire, where = t.normal_thickness, t.fire_thickness, ""
    elif rating in t.grades:
        normal = t.grades[rating]["normal_thickness"]
        fire = t.grades[rating]["fire_thickness"]
        where = f" for grade {rating}"
    else:
        raise ValueError(
            f"Case {case.id}: grade {rating} - the RFEM template has no {rating} "
            f"thicknesses (its thicknesses are {config.sizing.rating}). Add {rating} "
            f"multilayer thicknesses to the template and list them under "
            f"[template.grades.{rating}] in config.toml")
    if plies not in normal:
        raise ValueError(f"Case {case.id}: no {plies}-ply thickness{where} in the RFEM "
                         f"template (have {sorted(normal)} ply)")
    ambient = normal[plies]
    if not case.fire_min:
        return ambient, ambient
    key = (plies, int(case.fire_min))
    if key not in fire:
        raise ValueError(f"Case {case.id}: no fire thickness{where} for {plies}-ply at "
                         f"{case.fire_min} min in the RFEM template")
    return ambient, fire[key]


def build_case_geometry(case: Case, config: Config) -> PanelGeometry:
    """Ambient panel plus fire panel (shifted +Y), with unique object numbers."""
    spans, B, A = panel_layout(case, config)
    ambient_t, fire_t = thickness_numbers(case, config)
    offset = config.geometry.y_offset
    support = config.template.surface_support_no
    # Equal bays keep the original single main surface (and so the original
    # model); unequal bays get one surface per bay for per-bay deflection.
    split = len(spans) == 2 and abs(spans[0] - spans[1]) > 1e-6

    nodes = create_panel_nodes(spans, B, A, offset, split)
    lines = create_panel_lines(nodes, spans, B, A, offset, split)
    surfaces, bay_surfaces = create_panel_surfaces(
        nodes, lines, spans, B, A, offset, ambient_t, support, split)

    n_off, l_off, s_off = len(nodes), len(lines), len(surfaces)
    shift = B + config.geometry.fire_gap
    fire_nodes = [_key(x, y + shift) for x, y in nodes]
    fire_lines = [(a + n_off, b + n_off) for a, b in lines]
    fire_surfaces = [{"no": s["no"] + s_off,
                      "boundary_lines": [n + l_off for n in s["boundary_lines"]],
                      "support": s["support"], "thickness": fire_t}
                     for s in surfaces]

    return PanelGeometry(
        nodes=nodes + fire_nodes, lines=lines + fire_lines,
        surfaces=surfaces + fire_surfaces,
        ambient_surfaces=[s["no"] for s in surfaces],
        fire_surfaces=[s["no"] for s in fire_surfaces],
        L=sum(spans), B=B, A=A, spans=spans, bay_surfaces=bay_surfaces)
