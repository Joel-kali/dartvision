"""X01 (301 / 501 / 701 ...) with straight/double/master in and out."""

from __future__ import annotations

from functools import lru_cache

from ..board import Hit
from .base import DARTS_PER_TURN, DartResult, Game, Turn

MODES = ("straight", "double", "master")


def _allowed(mode: str, hit: Hit) -> bool:
    if mode == "straight":
        return hit.number != 0
    if mode == "double":
        return hit.is_double
    return hit.is_double or hit.is_triple


class X01(Game):
    mode = "x01"

    @classmethod
    def normalize_settings(cls, s: dict) -> dict:
        start = int(s.get("start", 501))
        if start < 2 or start > 10001:
            raise ValueError("Startwert ungültig")
        in_mode = s.get("in", "straight")
        out_mode = s.get("out", "double")
        if in_mode not in MODES or out_mode not in MODES:
            raise ValueError("Modus muss straight, double oder master sein")
        return {"start": start, "in": in_mode, "out": out_mode, "legs": max(1, int(s.get("legs", 1)))}

    @property
    def title(self) -> str:  # type: ignore[override]
        s = self.settings
        names = {"straight": "Single", "double": "Double", "master": "Master"}
        return f"{s['start']} · {names[s['in']]} In · {names[s['out']]} Out"

    def new_leg_state(self) -> dict:
        return {"remaining": [self.settings["start"]] * len(self.players),
                "opened": [self.settings["in"] == "straight"] * len(self.players)}

    def apply_dart(self, player: int, hit: Hit, turn: Turn) -> tuple[str, bool, int]:
        st = self.state
        if not st["opened"][player]:
            if not _allowed(self.settings["in"], hit):
                return DartResult.OK, False, 0
            st["opened"][player] = True
        rem = st["remaining"][player] - hit.score
        out = self.settings["out"]
        if rem < 0:
            return DartResult.BUST, True, 0
        if rem == 0:
            if out == "straight" or _allowed(out, hit):
                st["remaining"][player] = 0
                return DartResult.WIN, True, hit.score
            return DartResult.BUST, True, 0
        if rem == 1 and out != "straight":
            return DartResult.BUST, True, 0
        st["remaining"][player] = rem
        return DartResult.OK, True, hit.score

    def player_view(self, player: int) -> dict:
        return {"score": self.state["remaining"][player], "opened": self.state["opened"][player]}

    def extra_view(self) -> dict:
        p = self.current_player
        if p is None:
            return {"checkout": None}
        cur = self.current_turn
        left = DARTS_PER_TURN - (len(cur.darts) if cur else 0)
        rem = self.state["remaining"][p]
        if not self.state["opened"][p]:
            return {"checkout": None}
        route = checkout(rem, left, self.settings["out"])
        return {"checkout": [h.label for h in route] if route else None}


# --------------------------------------------------------------------------- checkout helper

_SINGLES = [Hit(n, 1) for n in range(1, 21)] + [Hit(25, 1)]
_DOUBLES = [Hit(n, 2) for n in range(1, 21)] + [Hit(25, 2)]
_TRIPLES = [Hit(n, 3) for n in range(1, 21)]
_ALL = _TRIPLES + _SINGLES + _DOUBLES

# commonly preferred finishing doubles first
_DOUBLE_PREF = [20, 16, 8, 18, 12, 10, 4, 14, 6, 2, 25, 19, 17, 15, 13, 11, 9, 7, 5, 3, 1]


def _finish_penalty(h: Hit) -> float:
    if h.is_double:
        return _DOUBLE_PREF.index(h.number)
    return 30 + (20 - min(h.number, 20))  # master out with a triple: less preferred


def _setup_penalty(h: Hit) -> float:
    if h.multiplier == 3:
        return {20: 0, 19: 0.5, 18: 1.5, 17: 2}.get(h.number, 3)
    if h.multiplier == 1:
        return 1 if h.number in (20, 19, 18, 17, 16) else 2.5
    return 5  # setting up with a double is unusual


@lru_cache(maxsize=4096)
def checkout(remaining: int, darts: int, out_mode: str = "double") -> tuple[Hit, ...] | None:
    """Suggested finishing route for `remaining` points with `darts` darts left, or None."""
    if remaining <= 0 or darts <= 0:
        return None
    finishers = _DOUBLES if out_mode == "double" else (_DOUBLES + _TRIPLES if out_mode == "master" else _ALL)
    best: tuple[float, tuple[Hit, ...]] | None = None
    for n in range(1, darts + 1):
        cands = []
        if n == 1:
            for f in finishers:
                if f.score == remaining:
                    cands.append((_finish_penalty(f), (f,)))
        elif n == 2:
            for a in _ALL:
                rest = remaining - a.score
                for f in finishers:
                    if f.score == rest:
                        cands.append((_setup_penalty(a) + _finish_penalty(f), (a, f)))
        else:
            for a in _ALL:
                for b in _ALL:
                    rest = remaining - a.score - b.score
                    if rest <= 0:
                        continue
                    for f in finishers:
                        if f.score == rest:
                            cands.append((_setup_penalty(a) + _setup_penalty(b) + _finish_penalty(f), (a, b, f)))
        if cands:
            best = min(cands, key=lambda c: c[0])
            break
    return best[1] if best else None
