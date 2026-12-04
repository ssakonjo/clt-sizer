"""Lamination grades for CLT design to CSA O86-24.

Specified strengths and moduli (MPa) of the lamination grades offered by the
point-supported panel design workbook ("TIM_CAN_SI_CLTPanelDesign_CSAO86-24",
table "MatlTables"), which follows CSA O86 Table 8.2.3 (E1/E2/V1/V2 layup
lamination grades).

Derived properties follow the same conventions as that table:

* ``E_perp`` (E90) = E / 30
* ``G``  (G0)      = E / 16
* ``G_perp`` (G90) = G / 10

Only ``fb``, ``fs``, ``fv``, ``E`` and ``E_perp`` enter the punching shear and
moment resistance calculation in :mod:`clt_sizer.o86`; the other values are
kept so the table is complete.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LaminationGrade:
    name: str
    fb: float       # bending, MPa
    ft: float       # tension parallel to grain, MPa
    fc: float       # compression parallel to grain, MPa
    fs: float       # rolling shear, MPa
    fv: float       # shear, MPa
    fcp: float      # compression perpendicular to grain, MPa
    E: float        # modulus of elasticity parallel to grain, MPa
    E05: float      # 5th percentile modulus of elasticity, MPa
    gamma: float    # unit weight, kN/m3
    rho: float      # density, kg/m3

    @property
    def E_perp(self) -> float:
        return self.E / 30

    @property
    def G(self) -> float:
        return self.E / 16

    @property
    def G_perp(self) -> float:
        return self.G / 10

    @property
    def is_msr(self) -> bool:
        """Machine stress-rated lumber (affects Kfi in fire design)."""
        return "MSR" in self.name.upper()


def _grade(name, **kw) -> LaminationGrade:
    return LaminationGrade(name=name, **kw)


# Names are kept exactly as in the workbook (including trailing spaces), so a
# layup written back to the workbook still resolves its VLOOKUPs.
GRADES: tuple[LaminationGrade, ...] = (
    _grade("2100 Fb-1.8E SPF MSR", fb=30.4, ft=17.7, fc=19.9, fs=0.5, fv=1.5, fcp=5.3,
           E=12400, E05=0.82 * 12400, gamma=4.3, rho=440),
    _grade("1950 Fb-1.7E SPF MSR", fb=28.2, ft=15.4, fc=19.3, fs=0.5, fv=1.5, fcp=5.3,
           E=11700, E05=0.82 * 11700, gamma=4.3, rho=440),
    _grade("1650 Fb-1.5E D.Fir-L MSR", fb=23.9, ft=11.4, fc=18.1, fs=0.63, fv=1.9, fcp=7,
           E=10300, E05=0.82 * 10300, gamma=4.8, rho=490),
    _grade("1200 Fb-1.2E Northern MSR", fb=17.4, ft=6.7, fc=15.1, fs=0.43, fv=1.3, fcp=3.5,
           E=8300, E05=0.82 * 8300, gamma=4.3, rho=440),
    _grade("S.S. D.Fir-L", fb=16.5, ft=10.6, fc=19, fs=0.6, fv=1.9, fcp=7,
           E=11000, E05=7000, gamma=4.8, rho=490),
    _grade("S.S. SPF ", fb=16.5, ft=8.6, fc=14.5, fs=0.5, fv=1.5, fcp=5.3,
           E=9500, E05=6500, gamma=4.3, rho=440),
    _grade("No. 1/No. 2 D.Fir-L", fb=10, ft=5.8, fc=14, fs=0.63, fv=1.9, fcp=7,
           E=11000, E05=7000, gamma=4.8, rho=490),
    _grade("No. 1/No. 2 SPF ", fb=11.8, ft=5.5, fc=11.5, fs=0.5, fv=1.5, fcp=5.3,
           E=9500, E05=6500, gamma=4.3, rho=440),
    _grade("No. 3/Stud D.Fir-L", fb=4.6, ft=2.1, fc=7.3, fs=0.63, fv=1.9, fcp=7,
           E=10000, E05=5500, gamma=4.8, rho=490),
    _grade("No. 3/Stud SPF", fb=7, ft=3.2, fc=9, fs=0.5, fv=1.5, fcp=5.3,
           E=9000, E05=5500, gamma=4.3, rho=440),
    _grade("No.3/Stud Northern", fb=4.5, ft=2, fc=5.2, fs=0.43, fv=1.3, fcp=3.5,
           E=6500, E05=4000, gamma=4.3, rho=440),
)

# Layup "E1": MSR major laminations, No. 3/Stud SPF minor laminations.
E1_MAJOR = "1950 Fb-1.7E SPF MSR"
E1_MINOR = "No. 3/Stud SPF"

# Grade (rating) -> (major lamination grade at 0 deg, minor at 90 deg), built
# from the grades above. E1 is the double-span sheet's layup; V2 is the
# single-span sheet's. More can be added in config.toml ([sizing.ratings]).
RATINGS: dict[str, tuple[str, str]] = {
    "E1": (E1_MAJOR, E1_MINOR),
    "E2": ("1650 Fb-1.5E D.Fir-L MSR", "No. 3/Stud D.Fir-L"),
    "E3": ("1200 Fb-1.2E Northern MSR", "No.3/Stud Northern"),
    "V1": ("No. 1/No. 2 D.Fir-L", "No. 3/Stud D.Fir-L"),
    "V2": ("No. 1/No. 2 SPF ", "No. 3/Stud SPF"),
}


def layup_for(rating: str, extra: dict | None = None) -> tuple[str, str]:
    """(major, minor) grade names for a rating such as "E1" or "V2"."""
    table = {**RATINGS, **{k.upper(): tuple(v) for k, v in (extra or {}).items()}}
    key = str(rating).strip().upper()
    if key not in table:
        raise ValueError(f"Unknown grade {rating!r}: use one of {', '.join(sorted(table))} "
                         "(or add it under [sizing.ratings] in config.toml)")
    major, minor = table[key]
    get_grade(major), get_grade(minor)          # fail early on a typo
    return major, minor


def get_grade(name: str) -> LaminationGrade:
    """Look a grade up by name (case-insensitive, like the workbook's VLOOKUP).

    Surrounding whitespace is ignored as a fallback, so "S.S. SPF" finds the
    table's "S.S. SPF " entry.
    """
    key = name.casefold()
    for g in GRADES:
        if g.name.casefold() == key:
            return g
    key = key.strip()
    for g in GRADES:
        if g.name.casefold().strip() == key:
            return g
    raise KeyError(f"Unknown lamination grade {name!r}; "
                   f"choose from {[g.name for g in GRADES]}")
