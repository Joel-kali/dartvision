from __future__ import annotations

from ..board import Hit
from .base import DartResult, Game, GameOver, Turn
from .cricket import Cricket
from .x01 import X01, checkout


class Practice(Game):
    """Free throwing: every dart scores its value, no winner. Good for testing the detection."""

    mode = "practice"
    title = "Freies Werfen"

    def new_leg_state(self) -> dict:
        return {"total": [0] * len(self.players)}

    def apply_dart(self, player: int, hit: Hit, turn: Turn):
        self.state["total"][player] += hit.score
        return DartResult.OK, True, hit.score

    def player_view(self, player: int) -> dict:
        return {"score": self.state["total"][player]}


GAMES: dict[str, type[Game]] = {"x01": X01, "cricket": Cricket, "practice": Practice}


def create_game(mode: str, players: list[str], settings: dict | None = None,
                events: list[dict] | None = None) -> Game:
    if mode not in GAMES:
        raise ValueError(f"Unbekannter Spielmodus: {mode}")
    return GAMES[mode](players, settings, events)


def load_game(data: dict) -> Game:
    return create_game(data["mode"], data["players"], data.get("settings"), data.get("events"))


__all__ = ["GAMES", "Game", "GameOver", "Hit", "X01", "Cricket", "Practice", "checkout", "create_game", "load_game"]
