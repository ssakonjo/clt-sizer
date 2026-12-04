"""CSA O86-24 check of a point-supported CLT panel, in pure Python.

This replaces the Excel workbook the sizing macro used to drive
("TIM_CAN_SI_CLTPanelDesign_CSAO86-24", sheets "Full panel- double span" and
"Full panel- single span"). For a panel strip it computes:

* effective section properties along the major (strong, 0 deg) and minor
  (weak, 90 deg) directions, by the transformed-section method (shear analogy
  without the shear term), ambient and after charring;
* factored moment resistance Mr (CSA O86 8.4.3.1, Annex B for fire);
* punching shear resistance at the columns (CSA O86 8.4.4.2 as the workbook
  applies it, with the Kr,pu / KTW factors per support condition) and the
  utilisation of the whole panel's shear Vf = wf * A against it.

Results agree with the workbook to floating-point precision, including the
places where the workbook departs from a clean reading of the standard. Those
are reproduced on purpose and marked "Workbook convention" below, so the
numbers do not change when the Excel step is removed. Review them before you
reuse this module for anything other than reproducing the macro.

Units: mm, MPa, N internally; kN, kNm (per strip width, 1000 mm by default),
kPa and m at the interface, the same as the workbook.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

from .o86_materials import E1_MAJOR, E1_MINOR, LaminationGrade, get_grade

MAX_LAYERS = 11            # the workbook's layer table holds 11 layers

# Result used for the fire utilisation when the fire capacity cannot be
# evaluated (section burnt through or too few residual layers); the double-
# span sheet returns this value, the single-span sheet shows an Excel error.
FIRE_UTIL_NOT_COMPUTABLE = 1e99

# --- resistance factors (CSA O86 8.4.3.1 / 8.4.4.2; Annex B.3.2 for fire) ---
PHI_BENDING = 0.9
PHI_SHEAR = 0.9
PHI_FIRE = 1.0

# --- punching shear: support conditions --------------------------------------
CORNER, EDGE = "Corner", "Edge"
PERIM_IN, PERIM_OUT = "Perimeter (inside)", "Perimeter (outside)"

# Kr,pu (punching shear resistance factor) and KTW (shear distribution factor)
# per support condition, as tabulated in the workbook.
KR_PU = {"Centre": 1.6, EDGE: 2.0, CORNER: 2.2, PERIM_IN: 1.9, PERIM_OUT: 1.9}
KTW_STRONG = {"Centre": 1.1, EDGE: 1.3, CORNER: 1.8, PERIM_IN: 1.6, PERIM_OUT: 1.6}
KTW_WEAK = {"Centre": 1.1, EDGE: 1.6, CORNER: 1.6, PERIM_IN: 1.1, PERIM_OUT: 1.1}

# Bearing width of the column, as a fraction of the base plate, per condition.
_BEARING_STRONG = {CORNER: 0.5, EDGE: 0.5, PERIM_IN: 0.6, PERIM_OUT: 0.6}
_BEARING_WEAK = {CORNER: 0.5, EDGE: 1.0, PERIM_IN: 1.0, PERIM_OUT: 0.65}

# Load spread through the panel depth at 35 degrees.
_TAN35 = math.tan(35 / 180 * math.pi)


@dataclass(frozen=True)
class _Column:
    """One column (support) checked for punching shear.

    ``strong_ref`` / ``fire_strong_ref``: index of the column whose condition
    is tested for "Corner" when choosing the load-spread depth along the strong
    axis. Workbook convention: for some columns the workbook tests another
    column's condition (a copy-paste artefact); this mirrors it.
    ``weak_fs_own``: the weak-axis rolling shear strength uses the layer-3
    (ambient) / layer-1 (fire) strength rather than the strong-axis value.
    """
    condition: str
    strong_ref: int
    fire_strong_ref: int
    weak_fs_own: bool
    weak_fire_fs_own: bool
    perimeter_count_strong: int = 1     # weight in the support perimeter
    in_ambient_check: bool = True


# Column layouts of the two sheets.
_DOUBLE_COLUMNS = (
    _Column(CORNER, 0, 0, True, True),
    _Column(EDGE, 0, 1, False, True, perimeter_count_strong=2),
    _Column(EDGE, 2, 2, False, False, perimeter_count_strong=2),
    _Column(CORNER, 3, 0, False, False),
    # Columns 5 and 6 only enter the fire check and the support perimeter.
    _Column(CORNER, 3, 0, False, False, in_ambient_check=False),
    _Column(CORNER, 3, 0, False, False, in_ambient_check=False),
)
_SINGLE_COLUMNS = (
    _Column(CORNER, 0, 0, True, True),
    _Column(EDGE, 0, 1, False, True),
    _Column(EDGE, 2, 2, False, False),
    _Column(CORNER, 3, 0, False, False),
)


# ---------------------------------------------------------------------------
# Spreadsheet value model.
#
# The workbook's fire branch relies on Excel semantics: a cell can hold a
# number, "" (an empty text result), or an error, and IFERROR turns errors
# into fallback values. To give the same answers for burnt-through sections
# we model the three cases: float, None (= ""), and _XlError.
# ---------------------------------------------------------------------------

class _XlError(ValueError):
    """An Excel error value (#VALUE!, #DIV/0!, ...)."""


def _num(x) -> float:
    """Value used in arithmetic: "" gives #VALUE!, errors propagate."""
    if isinstance(x, _XlError):
        raise x
    if x is None:
        raise _XlError("#VALUE!")
    return x


def _blank(x) -> bool:
    if isinstance(x, _XlError):
        raise x
    return x is None


def _sum(values) -> float:
    """SUM(): skips "", propagates errors."""
    total = 0.0
    for v in values:
        if isinstance(v, _XlError):
            raise v
        if v is not None:
            total += v
    return total


def _div(a, b) -> float:
    a, b = _num(a), _num(b)
    if b == 0:
        raise _XlError("#DIV/0!")
    return a / b


def _cell(fn):
    try:
        return fn()
    except _XlError as e:
        return e


def _ok(x) -> bool:
    return not isinstance(x, _XlError) and x is not None


# ---------------------------------------------------------------------------
# Inputs / outputs
# ---------------------------------------------------------------------------

@dataclass
class PanelDesignInput:
    """One panel check. Field comments give the workbook cell (double / single).

    Spans are bay dimensions in metres; the panel shear is wf times the total
    plan area (l1*w1 + l2*w2 for a double span, l1*w1 for a single span).
    """
    l1_m: float                     # C44 / C44  span length, bay 1
    w1_m: float                     # C45 / C45  span width, bay 1
    uls_load_kpa: float             # C48 / C48  total factored load wf (ULS)
    fire_load_kpa: float = 0.0      # C50 / C50  total load in the fire case
    layout: str = "double"          # "double" or "single"
    l2_m: float | None = None       # C46 (double only), defaults to l1
    w2_m: float | None = None       # C47 (double only), defaults to w1
    plies: int = 5                  # number of layers -> B15:B(14+plies) filled
    layer_thickness_mm: float = 35.0            # B15:B25
    layer_thicknesses_mm: Sequence[float] | None = None   # per layer, top first
    major_grade: str = E1_MAJOR     # E column, layers at 0 deg
    minor_grade: str = E1_MINOR     # E column, layers at 90 deg
    layer_grades: Sequence[str] | None = None        # per layer (overrides)
    layer_orientations: Sequence[int] | None = None  # D column, 0 or 90 per layer
    baseplate_mm: float = 300.0     # C56 / C55  base plate, strong direction
    baseplate_weak_mm: float | None = None   # I56 / I55, defaults to baseplate_mm
    fire_min: float = 0.0           # F11  fire resistance rating, minutes (0 = none)
    kd: float = 1.0                 # M29  load duration factor (8.3.2 / 5.3.2.2)
    ksb: float = 1.0                # M30  service condition factor, bending
    ksv: float = 1.0                # M34  service condition factor, shear
    kt: float = 1.0                 # M36  treatment factor
    kh: float = 1.0                 # M37  system factor
    kd_fire: float = 1.15           # M132 / M108  KD for fire (B.3.3)
    kh_fire: float = 1.0            # M134 / M110  KH for fire (B.3.4)
    kfi: float | None = None        # M133 / M109  None = 1.25 if any MSR, else 1.5
    strip_width_mm: float = 1000.0          # C12  by, strong-axis strip width
    strip_width_weak_mm: float = 1000.0     # C13  bx, weak-axis strip width
    # Workbook bug, mirrored by default: the single-span sheet has no
    # residual-thickness formula for layer 6 (cell C20), so with 6 or more
    # plies layer 6 is missing from its fire section. Set False for the
    # corrected calculation (then single span = double span in fire).
    single_span_layer6_fire_gap: bool = True

    def layers(self) -> list[tuple[float, int, LaminationGrade]]:
        """(thickness mm, orientation deg, grade) for each layer, top first."""
        n = self.plies
        if not 1 <= n <= MAX_LAYERS:
            raise ValueError(f"plies must be 1..{MAX_LAYERS}, got {n}")
        t = list(self.layer_thicknesses_mm or [self.layer_thickness_mm] * n)
        o = list(self.layer_orientations or [0 if i % 2 == 0 else 90 for i in range(n)])
        if self.layer_grades:
            g = [get_grade(name) for name in self.layer_grades]
        else:
            g = [get_grade(self.major_grade if oi == 0 else self.minor_grade) for oi in o]
        if not (len(t) == len(o) == len(g) == n):
            raise ValueError("layer thicknesses, orientations and grades must "
                             f"each list {n} layers")
        if any(oi not in (0, 90) for oi in o):
            raise ValueError("layer orientations must be 0 or 90 degrees")
        return list(zip(t, o, g))


@dataclass
class PanelDesignResult:
    """Outputs, same units as the workbook (kN, kNm per strip, mm).

    Naming follows :class:`clt_sizer.cases.Case`: ``mr_x`` is the strong-axis
    resistance (the workbook's "Mr,y", cell C38) and ``mr_y`` the weak-axis
    one ("Mr,x", I38).
    """
    vp_util: float              # F49 (double); C49/C52 (single)
    vp_fire_util: float         # F51; 0 without fire, 1e99 if not computable
    plies: int                  # C11
    mr_x: float                 # C38  strong-axis Mr, kNm
    mr_y: float                 # I38  weak-axis Mr, kNm
    mr_x_fire: float            # C134 / C110  strong-axis Mr in fire (0 if none)
    mr_y_fire: float            # I134 / I110  weak-axis Mr in fire (0 if none)
    vf_kn: float = 0.0                  # C49  panel shear wf*A
    vr_punching_kn: float = 0.0         # C52  punching shear capacity
    vf_fire_kn: float = 0.0             # C51
    vr_punching_fire_kn: float | None = None   # C53 (None: not computable)
    char_depth_mm: float | None = None  # F12
    fire_plies: int = 0                 # F13  residual layers after charring
    ei_eff_strong: float = 0.0          # C36  x10^9 N mm2
    ei_eff_weak: float = 0.0            # I36  x10^9 N mm2
    kfi: float = 0.0                    # M133
    column_vr_kn: list[tuple[float, float]] = field(default_factory=list)
    column_vr_fire_kn: list[tuple[float | None, float | None]] = field(default_factory=list)

    @property
    def mr_strong(self) -> float:
        return self.mr_x

    @property
    def mr_weak(self) -> float:
        return self.mr_y

    @property
    def passed(self) -> bool:
        return self.vp_util <= 1 and self.vp_fire_util <= 1


# ---------------------------------------------------------------------------
# Section properties
# ---------------------------------------------------------------------------

@dataclass
class _Section:
    ei: object          # effective bending stiffness EIeff, N mm2
    na: object          # neutral axis depth from the top of the counted layers
    q: object           # Qeff, first moment of area (transformed), mm3
    e_ref: object       # modulus the section is transformed to, MPa

    def i_over_q(self, e_ref=None):
        """Ieff / Qeff in mm, used for the shear stress at the N.A."""
        e = self.e_ref if e_ref is None else e_ref
        return _cell(lambda: _div(_div(self.ei, e), self.q))


def _first_moment(A, G, T, F, na, na_cond):
    """Qeff: first moment of area of the transformed section about the N.A.

    Workbook convention: for the layer that straddles the neutral axis the
    lever arm is taken as half the distance from the N.A. to the layer face
    (above) or to the next layer's centroid (below), and the partial area as
    A * (2 * arm / t). The larger of the "above" and "below" sums is used.
    ``na_cond`` is the N.A. used to decide which formula applies; it is the
    section's own N.A. except in the fire strong-axis section (see caller).
    """
    rows = range(MAX_LAYERS)

    def above(i):
        if _blank(A[i]) or A[i] == 0:
            return None
        x = _num(na) - _num(G[i])
        t = _num(T[i])
        if x < -t / 2:
            return None
        if x < t / 2:
            prev = G[i - 1] if i > 0 else None      # header above layer 1
            base = (prev + t / 2) if isinstance(prev, (int, float)) else _num(G[i]) / 2
            return abs(_num(na) - base) / 2
        return x

    def below(i):
        if _blank(A[i]) or A[i] == 0:
            return None
        y = _num(G[i]) - _num(na)
        t = _num(T[i])
        if y < -t / 2:
            return None
        if y < t / 2:
            nxt = G[i + 1] if i + 1 < MAX_LAYERS else 0.0   # empty row below
            return abs(_num(nxt) - _num(na) - t / 2) / 2
        return y

    K = [_cell(lambda i=i: above(i)) for i in rows]
    L = [_cell(lambda i=i: below(i)) for i in rows]

    def moment(arm, i, sign):
        if _blank(arm):
            return None
        t = _num(T[i])
        d = sign * (_num(na_cond) - _num(G[i]))
        if d < t / 2:
            return _num(F[i]) * (arm * 2 / t) * arm
        return arm * _num(F[i])

    M = [_cell(lambda i=i: moment(K[i], i, +1)) for i in rows]
    N = [_cell(lambda i=i: moment(L[i], i, -1)) for i in rows]
    return _cell(lambda: max(_sum(M), _sum(N)))


def _major_section(T, T_offset, n, layers, b, na_cond=None):
    """Strong-axis (0 deg) transformed section, CSA O86 8.4.3.1 / Annex A.

    T: thickness of each counted layer (None = no layer), T_offset: thickness
    used to place the layer centroids (Workbook convention: ambient thickness
    even in the fire section). With an even layer count the bottom
    (cross-) layer is ignored.
    """
    even = n % 2 == 0
    rows = range(MAX_LAYERS)
    E = [None] * MAX_LAYERS
    EI_own = [None] * MAX_LAYERS
    A = [None] * MAX_LAYERS
    G = [None] * MAX_LAYERS
    for i in rows:
        if T[i] is None:
            continue
        drop = even and i + 1 >= n
        _, orient, grade = layers[i]
        E[i] = 0.0 if drop else (grade.E if orient == 0 else grade.E_perp)
        EI_own[i] = 0.0 if drop else E[i] * b * T[i] ** 3 / 12
        A[i] = 0.0 if drop else b * T[i]
        if i == 0:
            G[i] = T[0] / 2
        else:
            G[i] = 0.0 if drop else _sum(T_offset[:i]) + T[i] / 2
    e_ref = E[0]
    F = [None if A[i] is None else _cell(lambda i=i: _div(A[i] * E[i], e_ref)) for i in rows]
    H = [None if A[i] is None else _cell(lambda i=i: _num(F[i]) * G[i]) for i in rows]
    na = _cell(lambda: _div(_sum(H), _sum(F)))

    def z(i):
        if i == 0:
            return abs(_num(na) - T[0] / 2)
        if even and i + 1 >= n:
            return 0.0
        return abs(_num(na) - _sum(T[:i]) - T[i] / 2)

    J = [None if A[i] is None else _cell(lambda i=i: E[i] * A[i] * _num(z(i)) ** 2) for i in rows]
    ei = _cell(lambda: _sum(EI_own) + _sum(J))
    q = _first_moment(A, G, T, F, na, na if na_cond is None else na_cond)
    return _Section(ei, na, q, e_ref)


def _minor_section(T, n, layers, b, e_ref):
    """Weak-axis (90 deg) transformed section.

    The outer layer(s) running in the major direction are ignored: layer 1
    always, and the bottom layer too when the layer count is odd. Centroids
    are measured from the top of layer 2. ``e_ref`` is the reference modulus
    of the transformed section (Workbook convention: the ambient section's
    layer-2 value, also for the fire section).
    """
    even = n % 2 == 0
    rows = range(MAX_LAYERS)
    E = [None] * MAX_LAYERS
    EI_own = [None] * MAX_LAYERS
    A = [None] * MAX_LAYERS
    G = [None] * MAX_LAYERS
    for i in rows:
        k = i + 1
        drop = k == 1 or (not even and k == n)
        if T[i] is None:
            G[i] = 0.0 if k == 1 else None
            continue
        _, orient, grade = layers[i]
        E[i] = 0.0 if drop else (grade.E_perp if orient == 0 else grade.E)
        EI_own[i] = E[i] * b * T[i] ** 3 / 12
        A[i] = 0.0 if drop else b * T[i]
        if k == 1:
            G[i] = 0.0
        elif k == 2:
            G[i] = T[i] / 2
        else:
            G[i] = 0.0 if drop else _sum(T[1:i]) + T[i] / 2
    if callable(e_ref):
        e_ref = e_ref(E)
    F = [None if A[i] is None else _cell(lambda i=i: _div(A[i] * E[i], e_ref)) for i in rows]
    H = [None if A[i] is None else _cell(lambda i=i: _num(F[i]) * G[i]) for i in rows]
    na = _cell(lambda: _div(_sum(H), _sum(F)))

    def z(i):
        k = i + 1
        if k == 1 or (not even and k == n):
            return 0.0
        return abs(_num(na) - _sum(T[1:i]) - T[i] / 2)

    J = [None if A[i] is None else _cell(lambda i=i: E[i] * A[i] * z(i) ** 2) for i in rows]
    ei = _cell(lambda: _sum(EI_own) + _sum(J))
    q = _first_moment(A, G, T, F, na, na)
    return _Section(ei, na, q, E[1])


def _char_depth(minutes: float) -> float:
    """Design char depth, CSA O86 Annex B: 0.65 mm/min one-dimensional charring
    plus a 7 mm zero-strength layer, built up linearly over the first 20 min."""
    return 0.65 * minutes + (7.0 if minutes > 20 else minutes / 20 * 7.0)


def _residual_layers(t, char):
    """Char each layer from the exposed (bottom) face up. A layer with 4 mm
    or less left is dropped."""
    burnt = [None] * MAX_LAYERS
    for i in reversed(range(MAX_LAYERS)):
        if t[i] is None:
            continue
        if i + 1 == MAX_LAYERS or t[i + 1] is None:
            burnt[i] = min(t[i], char)
        else:
            burnt[i] = min(char - _sum(burnt[i + 1:]), t[i])
    return [None if t[i] is None or t[i] - burnt[i] <= 4 else t[i] - burnt[i]
            for i in range(MAX_LAYERS)]


def _kfi(layers) -> float:
    """Kfi (CSA O86 Table B.3.9): 1.25 for MSR laminations, 1.5 otherwise.

    Workbook convention: the workbook tests the grades with an approximate
    MATCH on unsorted text; for alternating major/minor layups this equals
    "any MSR lamination", but irregular layups can give 1.5 even with MSR
    present. Pass ``kfi`` explicitly to reproduce such a case.
    """
    return 1.25 if any(g.is_msr for _, _, g in layers) else 1.5


# ---------------------------------------------------------------------------
# Design check
# ---------------------------------------------------------------------------

def design_panel(inp: PanelDesignInput) -> PanelDesignResult:
    if inp.layout not in ("single", "double"):
        raise ValueError("layout must be 'single' or 'double'")
    if inp.fire_min < 0:
        raise ValueError("fire_min must be >= 0")
    double = inp.layout == "double"
    columns = _DOUBLE_COLUMNS if double else _SINGLE_COLUMNS

    layers = inp.layers()
    n = len(layers)
    pad = [None] * (MAX_LAYERS - n)
    t = [lay[0] for lay in layers] + pad
    grade_at = [lay[2] for lay in layers] + pad
    layers_padded = list(layers) + pad

    def prop(i, name):
        g = grade_at[i] if i < MAX_LAYERS else None
        return None if g is None else getattr(g, name)

    by, bx = inp.strip_width_mm, inp.strip_width_weak_mm
    kfi = inp.kfi if inp.kfi is not None else _kfi(layers)
    htot = _sum(t)

    # ---- ambient section properties ------------------------------------
    major = _major_section(t, t, n, layers_padded, by)
    minor_amb = _minor_section(t, n, layers_padded, bx, lambda E: E[1])
    e_ref_weak = minor_amb.e_ref     # ambient layer-2 modulus (reused in fire)

    h_eff_major = htot - t[n - 1] if n % 2 == 0 else htot
    h_eff_minor = 0.0 if n <= 1 else (htot - t[0] if n % 2 == 0 else htot - t[0] - t[n - 1])

    # ---- moment resistance, CSA O86 8.4.3.1: Mr = phi Fb Seff Krb -------
    # Fb = fb KD KH KSb KT;  Seff = EIeff / E1 / (distance N.A. to extreme fibre)
    def moment_resistance(phi, fb, ei, e1, na, h_eff, krb):
        s_eff = _div(_div(ei, e1), max(_num(na), h_eff - _num(na)))
        return phi * fb * s_eff * krb / 1e6

    k_ambient = inp.kd * inp.kh * inp.ksb * inp.kt
    krb_major = 1.0 if n <= 2 else 0.85
    mr_major = _num(_cell(lambda: moment_resistance(
        PHI_BENDING, _num(prop(0, "fb")) * k_ambient, major.ei, prop(0, "E"),
        major.na, h_eff_major, krb_major)))
    mr_minor = _num(_cell(lambda: moment_resistance(
        PHI_BENDING, _num(prop(1, "fb")) * k_ambient, minor_amb.ei, prop(1, "E"),
        minor_amb.na, h_eff_minor, 1.0)))
    major_i_over_q = major.i_over_q()
    minor_i_over_q = minor_amb.i_over_q()

    # ---- punching shear (8.4.4.2 as applied by the workbook) -------------
    # Vr,col = Kr,pu / KTW * beff * phi * Fs * (Ieff/Qeff), with
    # beff = bearing width + load spread (h_eff or h_eff/2) * tan 35 deg.
    # Panel capacity = min over columns of Vr,col * (C_total / bearing width).
    bp_s = inp.baseplate_mm
    bp_w = inp.baseplate_weak_mm if inp.baseplate_weak_mm is not None else bp_s
    b_strong = [bp_s * _BEARING_STRONG[c.condition] for c in columns]
    b_weak = [bp_w * _BEARING_WEAK[c.condition] for c in columns]
    # Support perimeter C_total. Workbook convention: on the double-span sheet
    # the edge columns' strong-direction widths are counted twice.
    c_total = sum(c.perimeter_count_strong * bs + bw
                  for c, bs, bw in zip(columns, b_strong, b_weak))

    k_shear = inp.kd * inp.kh * inp.ksv * inp.kt
    rolling = lambda i_fv, i_fs: _num(prop(i_fv, "fv") if n <= 2 else prop(i_fs, "fs"))
    fs_strong = rolling(0, 1) * k_shear            # fs of layer 2 (rolling shear)
    fs_weak_own = _cell(lambda: rolling(1, 2) * k_shear)   # layer 3, column 1 only

    def vr_col(cond, beff, phi, fs, i_over_q, ktw):
        return KR_PU[cond] / ktw[cond] * beff * phi * _num(fs) * _num(i_over_q) / 1000

    col_vr = []
    capacities = []
    for idx, c in enumerate(columns):
        cond_ref = columns[c.strong_ref].condition
        spread_s = h_eff_major / 2 if (c.condition == EDGE or cond_ref == CORNER) else h_eff_major
        # Workbook convention: the weak-axis spread also uses the strong-axis
        # effective depth (the fire check uses the weak-axis residual depth).
        spread_w = h_eff_major / 2 if c.condition == CORNER else h_eff_major
        vs = vr_col(c.condition, b_strong[idx] + spread_s * _TAN35, PHI_SHEAR,
                    fs_strong, major_i_over_q, KTW_STRONG)
        vw = vr_col(c.condition, b_weak[idx] + spread_w * _TAN35, PHI_SHEAR,
                    fs_weak_own if c.weak_fs_own else fs_strong, minor_i_over_q, KTW_WEAK)
        col_vr.append((vs, vw))
        if c.in_ambient_check:
            capacities += [vs * c_total / b_strong[idx], vw * c_total / b_weak[idx]]
    vr_punch = min(capacities)

    area = inp.l1_m * inp.w1_m
    if double:
        area += (inp.l2_m if inp.l2_m is not None else inp.l1_m) * \
                (inp.w2_m if inp.w2_m is not None else inp.w1_m)
    vf = area * inp.uls_load_kpa
    vf_fire = area * inp.fire_load_kpa

    result = PanelDesignResult(
        vp_util=vf / vr_punch, vp_fire_util=0.0, plies=n,
        mr_x=mr_major, mr_y=mr_minor, mr_x_fire=0.0, mr_y_fire=0.0,
        vf_kn=vf, vr_punching_kn=vr_punch, vf_fire_kn=vf_fire,
        ei_eff_strong=_num(major.ei) / 1e9, ei_eff_weak=_num(minor_amb.ei) / 1e9,
        kfi=kfi, column_vr_kn=col_vr)
    if inp.fire_min == 0:
        return result

    # ---- fire design, CSA O86 Annex B -------------------------------------
    char = _char_depth(inp.fire_min)
    tf = _residual_layers(t, char)
    holes = set()
    if not double and inp.single_span_layer6_fire_gap:
        tf[5] = None            # see PanelDesignInput.single_span_layer6_fire_gap
        holes.add(5)
    nf = sum(1 for x in tf if x is not None)

    def tf_of_layer(k):
        """Residual thickness of layer k (1-based), as the workbook's lookup
        returns it: the empty cell of the layer-6 gap reads as 0."""
        return 0.0 if k - 1 in holes else _num(tf[k - 1])
    result.char_depth_mm = char
    result.fire_plies = nf
    htot_f = _sum(tf)

    # Residual section: char from the bottom face, same rules as ambient but
    # with nf residual layers. Workbook convention: in the strong-axis fire
    # section the first-moment formula tests the layers against the weak-axis
    # fire N.A.
    minor_f = _minor_section(tf, nf, layers_padded, bx, e_ref_weak)
    major_f = _major_section(tf, t, nf, layers_padded, by, na_cond=minor_f.na)
    major_f_i_over_q = major_f.i_over_q()
    minor_f_i_over_q = minor_f.i_over_q()

    h_eff_major_f = _cell(lambda: 0.0 if nf <= 1 else (
        htot_f - tf_of_layer(nf) if nf % 2 == 0 else htot_f))
    h_eff_minor_f = _cell(lambda: 0.0 if nf <= 1 else (
        htot_f - _num(tf[0]) if nf % 2 == 0 else htot_f - _num(tf[0]) - tf_of_layer(nf)))

    k_fire = inp.kd_fire * inp.kh_fire * inp.kt * kfi   # B.3.3, B.3.4, Table B.3.9
    mr_major_f = _cell(lambda: moment_resistance(
        PHI_FIRE, _num(prop(0, "fb")) * k_fire * inp.ksb, major_f.ei, prop(0, "E"),
        major_f.na, _num(h_eff_major_f), 1.0 if nf <= 2 else 0.85))
    # Workbook convention: Krb = 0.85 for an even residual layer count, else 1.
    mr_minor_f = _cell(lambda: moment_resistance(
        PHI_FIRE, _num(prop(1, "fb")) * k_fire * inp.ksb, minor_f.ei, prop(1, "E"),
        minor_f.na, _num(h_eff_minor_f), 0.85 if nf % 2 == 0 else 1.0))
    # Both sheets show these as 0 (double, via IFERROR) or an error (single)
    # when the residual section cannot carry them; report 0.
    result.mr_x_fire = mr_major_f if _ok(mr_major_f) else 0.0
    result.mr_y_fire = mr_minor_f if _ok(mr_minor_f) else 0.0

    k_shear_f = inp.kd_fire * inp.kh_fire * inp.ksv * inp.kt * kfi
    fs_strong_f = _cell(lambda: rolling(0, 1) * k_shear_f)
    # Workbook convention: columns 1-2 use layer 1's fs on the weak axis.
    fs_weak_f_own = _cell(lambda: rolling(1, 0) * k_shear_f)

    col_vr_f = []
    capacities_f = []
    for idx, c in enumerate(columns):
        cond_ref = columns[c.fire_strong_ref].condition
        half_s = c.condition == EDGE or cond_ref == CORNER
        half_w = c.condition == CORNER
        vs = _cell(lambda: vr_col(c.condition, b_strong[idx] + _num(h_eff_major_f)
                                  * (0.5 if half_s else 1.0) * _TAN35, PHI_FIRE,
                                  fs_strong_f, major_f_i_over_q, KTW_STRONG))
        vw = _cell(lambda: vr_col(c.condition, b_weak[idx] + _num(h_eff_minor_f)
                                  * (0.5 if half_w else 1.0) * _TAN35, PHI_FIRE,
                                  fs_weak_f_own if c.weak_fire_fs_own else fs_strong_f,
                                  minor_f_i_over_q, KTW_WEAK))
        col_vr_f.append((vs if _ok(vs) else None, vw if _ok(vw) else None))
        capacities_f += [_cell(lambda: _num(vs) * c_total / b_strong[idx]),
                         _cell(lambda: _num(vw) * c_total / b_weak[idx])]
    result.column_vr_fire_kn = col_vr_f

    vr_fire = _cell(lambda: min(_num(v) for v in capacities_f))
    if _ok(vr_fire) and vr_fire != 0:
        result.vr_punching_fire_kn = vr_fire
        result.vp_fire_util = vf_fire / vr_fire
    else:
        result.vp_fire_util = FIRE_UTIL_NOT_COMPUTABLE
    return result


# ---------------------------------------------------------------------------
# Sizing loop (replaces the Excel-driven sizing.size_case)
# ---------------------------------------------------------------------------

def factored_loads(sdl_kpa: float, live_kpa: float, sizing) -> tuple[float, float]:
    """ULS and fire-case loads as the macro computed them (no self-weight)."""
    uls = sizing.uls_dead_factor * sdl_kpa + sizing.uls_live_factor * live_kpa
    fire = sizing.fire_dead_factor * sdl_kpa + sizing.fire_live_factor * live_kpa
    return uls, fire


def layout_for_sheet(sheet: str) -> str:
    return "single" if "single" in sheet.lower() else "double"


def size_panel(case, config, layout: str | None = None, **overrides):
    """Find the first ply count / base plate that passes punching shear.

    Same search and side effects as :func:`clt_sizer.sizing.size_case`: plies
    in ``config.sizing.plies`` order, then square base plates in
    ``config.sizing.baseplates_mm`` order; the first combination with
    Vp util <= 1 and Vp fire util <= 1 is written to ``case``. If none
    passes, the case is marked failed and its sizing fields are cleared.

    ``layout`` defaults to the case's own layout (single or double span);
    a double span's second bay is ``case.span2_m`` (blank = same as the
    first). ``overrides`` are passed to :class:`PanelDesignInput` (e.g.
    ``major_grade=...``).
    """
    from .sizing import SizingResult

    from .o86_materials import layup_for

    s = config.sizing
    rating = (getattr(case, "rating", None) or s.rating).strip().upper()
    if "major_grade" not in overrides and "layer_grades" not in overrides:
        overrides["major_grade"], overrides["minor_grade"] = layup_for(rating, s.ratings)
    layout = layout or getattr(case, "layout", None) or layout_for_sheet(s.sheet)
    span2 = getattr(case, "span2_m", None) or case.long_m
    overrides.setdefault("single_span_layer6_fire_gap", s.single_span_layer6_fire_gap)
    uls, fire = factored_loads(case.sdl_kpa, case.live_kpa, s)
    trials = 0
    for plies in s.plies:
        if plies > MAX_LAYERS:
            raise ValueError(f"{plies} plies exceed the workbook's {MAX_LAYERS} layers")
        for bp in s.baseplates_mm:
            trials += 1
            res = design_panel(PanelDesignInput(
                layout=layout, l1_m=case.long_m, w1_m=case.short_m,
                l2_m=span2, w2_m=case.short_m,
                uls_load_kpa=uls, fire_load_kpa=fire, plies=plies,
                layer_thickness_mm=s.layer_thickness_mm,
                baseplate_mm=bp, baseplate_weak_mm=bp,
                fire_min=case.fire_min, kd=case.kd, **overrides))
            if res.vp_util <= 1 and res.vp_fire_util <= 1:
                case.baseplate_mm = bp
                case.vp_util = res.vp_util
                case.vp_fire_util = res.vp_fire_util
                case.plies = res.plies
                case.rating = rating
                case.mr_x = res.mr_x              # strong axis (sheet C38)
                case.mr_y = res.mr_y              # weak axis (sheet I38)
                case.mr_x_fire = res.mr_x_fire
                case.mr_y_fire = res.mr_y_fire
                case.sizing_failed = False
                return SizingResult(True, case.plies, bp, res.vp_util,
                                    res.vp_fire_util, trials)

    case.sizing_failed = True
    case.rating = rating            # an input: kept so the case can be re-run
    for name in ("baseplate_mm", "plies", "vp_util", "vp_fire_util",
                 "mr_x", "mr_y", "mr_x_fire", "mr_y_fire"):
        setattr(case, name, None)
    return SizingResult(False, trials=trials)
