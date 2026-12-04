"""The running game: connects detected darts / takeouts with the game rules and persists everything."""

from __future__ import annotations

import logging
from typing import Callable

from .board import Hit
from .games import Game, GameOver, create_game, load_game
from .storage import Storage

log = logging.getLogger("dartvision.session")


class GameSession:
    def __init__(self, storage: Storage):
        self.storage = storage
        self.game: Game | None = None
        self.game_id: int | None = None
        self.awaiting_takeout = False
        self.last_detection: dict | None = None
        self.notice: str = ""
        # informed about the truth the player enters: (detection id or None for a typed-in dart, label)
        self.truth_hook: Callable[[str | None, str], None] | None = None
        self._restore()

    # ------------------------------------------------------------------ persistence
    def _restore(self) -> None:
        gid = self.storage.get("active_game")
        if gid is None:
            return
        row = self.storage.game(int(gid))
        if not row or row["finished"]:
            return
        try:
            self.game = load_game(row["data"])
            self.game_id = row["id"]
        except Exception:
            log.exception("could not restore game %s", gid)

    def _save(self) -> None:
        if self.game is None or self.game_id is None:
            return
        winner = self.game.players[self.game.winner] if self.game.winner is not None else None
        self.storage.update_game(self.game_id, self.game.serialize(), self.game.winner is not None, winner)

    # ------------------------------------------------------------------ game management
    def new_game(self, mode: str, players: list[str], settings: dict | None = None) -> None:
        game = create_game(mode, players, settings)
        self.game = game
        self.game_id = self.storage.create_game(mode, game.title, game.players, game.serialize())
        self.storage.set("active_game", self.game_id)
        self.awaiting_takeout = False
        self.notice = ""

    def rematch(self) -> None:
        if self.game is None:
            raise ValueError("Kein Spiel")
        players = self.game.players[1:] + self.game.players[:1]   # rotate who starts
        self.new_game(self.game.mode, players, self.game.settings)

    def end_game(self) -> None:
        self._save()
        self.game = None
        self.game_id = None
        self.storage.set("active_game", None)
        self.awaiting_takeout = False

    def _require_game(self) -> Game:
        if self.game is None:
            raise ValueError("Kein laufendes Spiel")
        return self.game

    # ------------------------------------------------------------------ events from the engine
    def on_detected_dart(self, ev: dict) -> dict:
        """Returns a small dict describing what happened (for the UI)."""
        located = ev["located"]
        self.last_detection = {"id": ev["id"], **located}
        self.storage.log_detection(ev["id"], self.game_id, located)
        if self.game is None or self.game.winner is not None:
            return {"accepted": False, "reason": "no_game"}
        if self.awaiting_takeout:
            self.notice = "Erst die Darts ziehen (oder »Weiter« tippen)"
            return {"accepted": False, "reason": "awaiting_takeout"}
        hit = Hit.from_dict(located["hit"])
        meta = {"source": "auto", "detection_id": ev["id"], "confidence": located["confidence"],
                "x": located["x"], "y": located["y"]}
        status = self.game.add_dart(hit, meta)
        self._after_turn_change(status)
        self._save()
        return {"accepted": True, **status}

    def on_takeout(self) -> None:
        self.notice = ""
        g = self.game
        if g is not None and g.winner is None:
            cur = g.current_turn
            if cur is not None and cur.darts:
                g.end_turn()      # remaining darts missed the board
                self._save()
        self.awaiting_takeout = False

    def _after_turn_change(self, status: dict) -> None:
        if status["turn_closed"]:
            self.awaiting_takeout = True
            if status["bust"]:
                self.notice = "Bust!"
            elif status["winner"] is not None:
                self.notice = "Spiel gewonnen!"
            elif status["leg_won"]:
                self.notice = "Leg gewonnen!"
            else:
                self.notice = "Darts ziehen"
        else:
            self.notice = ""

    # ------------------------------------------------------------------ manual input
    def manual_dart(self, hit: Hit) -> dict:
        g = self._require_game()
        try:
            status = g.add_dart(hit, {"source": "manual"})
        except GameOver:
            raise ValueError("Spiel ist beendet")
        self._after_turn_change(status)
        self._save()
        self._truth(None, hit.label)
        return status

    def _truth(self, detection_id: str | None, label: str) -> None:
        if self.truth_hook is not None:
            try:
                self.truth_hook(detection_id, label)
            except Exception:
                log.exception("truth hook failed")

    def correct(self, event_index: int, hit: Hit) -> None:
        g = self._require_game()
        ev = g.events[event_index] if 0 <= event_index < len(g.events) else None
        g.correct(event_index, hit)
        det_id = (ev or {}).get("meta", {}).get("detection_id")
        if det_id:
            self.storage.mark_corrected(det_id, hit.label)
            self._truth(det_id, hit.label)
        last = g.last_turn()
        self.awaiting_takeout = bool(last and last.closed and self.awaiting_takeout)
        self._save()

    def undo(self) -> None:
        g = self._require_game()
        g.undo()
        self.awaiting_takeout = False
        self.notice = ""
        self._save()

    def next_turn(self) -> None:
        """'Weiter' button: the player is done (darts pulled or missed)."""
        g = self._require_game()
        if g.winner is not None:
            return
        if self.awaiting_takeout:
            self.awaiting_takeout = False
        else:
            g.end_turn()
        self.notice = ""
        self._save()

    # ------------------------------------------------------------------ view
    def state(self) -> dict:
        return {
            "game": self.game.to_dict() if self.game else None,
            "game_id": self.game_id,
            "awaiting_takeout": self.awaiting_takeout,
            "notice": self.notice,
            "last_detection": self.last_detection,
        }
