"""Cricket (15-20 + Bull), standard or cut-throat scoring."""

from __future__ import annotations

from ..board import Hit
from .base import DartResult, Game, Turn

TARGETS = (20, 19, 18, 17, 16, 15, 25)


class Cricket(Game):
    mode = "cricket"

    @classmethod
    def normalize_settings(cls, s: dict) -> dict:
        variant = s.get("variant", "standard")
        if variant not in ("standard", "cutthroat"):
            raise ValueError("Variante muss standard oder cutthroat sein")
        return {"variant": variant, "legs": max(1, int(s.get("legs", 1)))}

    @property
    def title(self) -> str:  # type: ignore[override]
        return "Cricket" + (" · Cut-Throat" if self.settings["variant"] == "cutthroat" else "")

    def new_leg_state(self) -> dict:
        n = len(self.players)
        return {"marks": [{str(t): 0 for t in TARGETS} for _ in range(n)], "points": [0] * n}

    def _closed_by_all_others(self, player: int, target: int) -> bool:
        return all(self.state["marks"][q][str(target)] >= 3 for q in range(len(self.players)) if q != player)

    def apply_dart(self, player: int, hit: Hit, turn: Turn) -> tuple[str, bool, int]:
        if hit.number not in TARGETS:
            return DartResult.OK, hit.number != 0, 0
        st = self.state
        key = str(hit.number)
        scored = 0
        for _ in range(hit.multiplier):
            if st["marks"][player][key] < 3:
                st["marks"][player][key] += 1
                self.stats[player]["marks"] += 1
            elif not self._closed_by_all_others(player, hit.number):
                self.stats[player]["marks"] += 1
                if self.settings["variant"] == "standard":
                    st["points"][player] += hit.number
                    scored += hit.number
                else:
                    for q in range(len(self.players)):
                        if q != player and st["marks"][q][key] < 3:
                            st["points"][q] += hit.number
        if self._has_won(player):
            return DartResult.WIN, True, scored
        return DartResult.OK, True, scored

    def _has_won(self, player: int) -> bool:
        st = self.state
        if any(st["marks"][player][str(t)] < 3 for t in TARGETS):
            return False
        mine = st["points"][player]
        others = [st["points"][q] for q in range(len(self.players)) if q != player]
        if not others:
            return True
        if self.settings["variant"] == "standard":
            return mine >= max(others)
        return mine <= min(others)

    def player_view(self, player: int) -> dict:
        return {"score": self.state["points"][player], "marks": self.state["marks"][player]}

    def extra_view(self) -> dict:
        return {"targets": list(TARGETS)}

    def _stat_view(self, i: int) -> dict:
        s = self.stats[i]
        rounds = max(s["turns"], 1)
        return {**s, "mpr": round(s["marks"] / rounds, 2)}
