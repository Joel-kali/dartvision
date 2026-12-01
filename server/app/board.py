"""Dartboard geometry and scoring.

Board coordinate system (used everywhere on the server):
    * origin = centre of the bullseye
    * x axis to the right (towards the 6), y axis up (towards the 20)
    * units = millimetres
    * z axis points out of the board towards the player (used by the 3D camera model)
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

# Clockwise starting at the top.
SEGMENT_ORDER: tuple[int, ...] = (20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5)
SEGMENT_WIDTH_DEG = 18.0


@dataclass(frozen=True)
class BoardSpec:
    """Radii in mm (measured to the wire centre, regulation WDF/BDO board)."""

    bull_inner: float = 6.35
    bull_outer: float = 15.9
    triple_inner: float = 99.0
    triple_outer: float = 107.0
    double_inner: float = 162.0
    double_outer: float = 170.0

    @classmethod
    def from_dict(cls, data: dict | None) -> "BoardSpec":
        if not data:
            return cls()
        known = {k: float(v) for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_SPEC = BoardSpec()


@dataclass(frozen=True)
class Hit:
    """A scored dart. number: 0 = miss, 1..20, 25 = bull. multiplier: 0 (miss), 1, 2, 3."""

    number: int
    multiplier: int

    def __post_init__(self) -> None:
        if self.number == 0 or self.multiplier == 0:
            object.__setattr__(self, "number", 0)
            object.__setattr__(self, "multiplier", 0)
        elif self.number == 25:
            if self.multiplier not in (1, 2):
                raise ValueError("Bull kann nur einfach (25) oder doppelt (50) sein")
        elif not (1 <= self.number <= 20) or self.multiplier not in (1, 2, 3):
            raise ValueError(f"Ungültiger Treffer: {self.number}x{self.multiplier}")

    @property
    def score(self) -> int:
        return self.number * self.multiplier

    @property
    def is_double(self) -> bool:
        return self.multiplier == 2

    @property
    def is_triple(self) -> bool:
        return self.multiplier == 3

    @property
    def label(self) -> str:
        if self.number == 0:
            return "Miss"
        if self.number == 25:
            return "Bull" if self.multiplier == 2 else "25"
        return f"{'SDT'[self.multiplier - 1]}{self.number}"

    def to_dict(self) -> dict:
        return {"number": self.number, "multiplier": self.multiplier, "score": self.score, "label": self.label}

    @classmethod
    def from_dict(cls, data: dict) -> "Hit":
        return cls(int(data["number"]), int(data["multiplier"]))

    @classmethod
    def parse(cls, text: str) -> "Hit":
        """Parse labels like 'T20', 'D16', 'S5', '5', '25', 'Bull', '50', 'Miss'."""
        t = text.strip().upper()
        if t in ("MISS", "M", "0", ""):
            return cls(0, 0)
        if t in ("BULL", "DB", "50", "D25"):
            return cls(25, 2)
        if t in ("25", "SB", "S25"):
            return cls(25, 1)
        mult = 1
        if t[0] in "SDT":
            mult = "SDT".index(t[0]) + 1
            t = t[1:]
        return cls(int(t), mult)


MISS = Hit(0, 0)


def polar(x: float, y: float) -> tuple[float, float]:
    """Return (radius mm, angle in degrees, counter-clockwise from +x, in [0, 360))."""
    return math.hypot(x, y), math.degrees(math.atan2(y, x)) % 360.0


def segment_index_at(angle_deg: float) -> int:
    """Index into SEGMENT_ORDER for a polar angle (deg, ccw from +x)."""
    clockwise_from_top = (90.0 - angle_deg + SEGMENT_WIDTH_DEG / 2) % 360.0
    return int(clockwise_from_top // SEGMENT_WIDTH_DEG) % 20


def segment_center_angle(number: int) -> float:
    i = SEGMENT_ORDER.index(number)
    return (90.0 - i * SEGMENT_WIDTH_DEG) % 360.0


def boundary_angle(index: int) -> float:
    """Angle of the wire *after* SEGMENT_ORDER[index] going clockwise (e.g. index 0 -> 20|1)."""
    return (90.0 - SEGMENT_WIDTH_DEG / 2 - index * SEGMENT_WIDTH_DEG) % 360.0


def score_point(x: float, y: float, spec: BoardSpec = DEFAULT_SPEC) -> Hit:
    r, ang = polar(x, y)
    if r <= spec.bull_inner:
        return Hit(25, 2)
    if r <= spec.bull_outer:
        return Hit(25, 1)
    if r > spec.double_outer:
        return MISS
    number = SEGMENT_ORDER[segment_index_at(ang)]
    if spec.triple_inner <= r <= spec.triple_outer:
        return Hit(number, 3)
    if spec.double_inner <= r <= spec.double_outer:
        return Hit(number, 2)
    return Hit(number, 1)


def distance_to_wire(x: float, y: float, spec: BoardSpec = DEFAULT_SPEC) -> float:
    """Shortest distance (mm) from the point to any wire. Small values = ambiguous hit."""
    r, ang = polar(x, y)
    radial = min(abs(r - rr) for rr in (spec.bull_inner, spec.bull_outer, spec.triple_inner,
                                        spec.triple_outer, spec.double_inner, spec.double_outer))
    if r <= spec.bull_outer or r > spec.double_outer:
        return radial
    clockwise_from_top = (90.0 - ang + SEGMENT_WIDTH_DEG / 2) % SEGMENT_WIDTH_DEG
    deg_to_wire = min(clockwise_from_top, SEGMENT_WIDTH_DEG - clockwise_from_top)
    tangential = r * math.sin(math.radians(deg_to_wire))
    return min(radial, tangential)


def point_at(radius: float, angle_deg: float) -> tuple[float, float]:
    a = math.radians(angle_deg)
    return radius * math.cos(a), radius * math.sin(a)


def calibration_points(spec: BoardSpec = DEFAULT_SPEC) -> dict[str, tuple[float, float]]:
    """Named reference points a user can click in a camera image.

    'D20|1'  = outer edge of the double ring on the wire between 20 and 1
    'T20|1'  = outer edge of the triple ring on the same wire
    'Bull'   = centre of the bullseye
    """
    pts: dict[str, tuple[float, float]] = {"Bull": (0.0, 0.0)}
    for i, number in enumerate(SEGMENT_ORDER):
        nxt = SEGMENT_ORDER[(i + 1) % 20]
        ang = boundary_angle(i)
        pts[f"D{number}|{nxt}"] = point_at(spec.double_outer, ang)
        pts[f"T{number}|{nxt}"] = point_at(spec.triple_outer, ang)
    return pts


# The four well spread default points (roughly 90 degrees apart).
DEFAULT_CALIBRATION_ORDER: tuple[str, ...] = ("D20|1", "D6|10", "D3|19", "D11|14")
