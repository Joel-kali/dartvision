"""Event-sourced game base class.

A game is fully described by its settings, the player names and an ordered list of events:
    {"t": "dart", "hit": {"number": 20, "multiplier": 3}, "meta": {...}}
    {"t": "next"}                  # end the current turn early (e.g. darts missed the board)
The visible state is always recomputed by replaying the events. Undo = drop the last event,
correction = replace the hit of a dart event. This keeps every rule (bust, legs, winner) consistent.
"""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..board import Hit

DARTS_PER_TURN = 3


@dataclass
class TurnDart:
    event_index: int
    hit: Hit
    meta: dict
    counted: bool = True           # False for darts that did not score (e.g. before double-in)

    def to_dict(self) -> dict:
        d = {"event": self.event_index, **self.hit.to_dict(), "counted": self.counted}
        for k in ("source", "confidence", "x", "y", "corrected", "detection_id"):
            if k in self.meta:
                d[k] = self.meta[k]
        return d


@dataclass
class Turn:
    player: int
    leg: int
    darts: list[TurnDart] = field(default_factory=list)
    closed: bool = False
    bust: bool = False
    finished_leg: bool = False
    points: int = 0               # points this turn counted for (0 on bust)

    def to_dict(self) -> dict:
        return {"player": self.player, "leg": self.leg, "darts": [d.to_dict() for d in self.darts],
                "closed": self.closed, "bust": self.bust, "finished_leg": self.finished_leg,
                "points": self.points}


class DartResult:
    OK = "ok"
    BUST = "bust"
    WIN = "win"


class Game(ABC):
    mode: str = "base"
    title: str = ""

    def __init__(self, players: list[str], settings: dict | None = None, events: list[dict] | None = None):
        if not players:
            raise ValueError("Mindestens ein Spieler")
        if len(players) > 8:
            raise ValueError("Maximal 8 Spieler")
        self.players = [str(p).strip() or f"Spieler {i + 1}" for i, p in enumerate(players)]
        self.settings = self.normalize_settings(settings or {})
        self.events: list[dict] = []
        self.legs_to_win = max(1, int(self.settings.get("legs", 1)))
        self._replay_from(events or [])

    # ------------------------------------------------------------------ subclass API
    @classmethod
    def normalize_settings(cls, settings: dict) -> dict:
        return dict(settings)

    @abstractmethod
    def new_leg_state(self) -> dict:
        """Fresh per-leg state (scores etc.)."""

    @abstractmethod
    def apply_dart(self, player: int, hit: Hit, turn: Turn) -> tuple[str, bool, int]:
        """Mutate self.state for one dart. Returns (DartResult, counted, points)."""

    @abstractmethod
    def player_view(self, player: int) -> dict:
        """Per-player data for the UI (score, marks, ...)."""

    def extra_view(self) -> dict:
        return {}

    # ------------------------------------------------------------------ replay machinery
    def _start_leg(self) -> None:
        self.state = self.new_leg_state()
        self.leg_starter = (self.leg_index) % len(self.players)

    def _replay_from(self, events: list[dict]) -> None:
        self.events = []
        self.turns: list[Turn] = []
        self.legs_won = [0] * len(self.players)
        self.leg_index = 0
        self.winner: int | None = None
        self.stats = [{"darts": 0, "points": 0, "turns": 0, "busts": 0, "marks": 0} for _ in self.players]
        self._start_leg()
        self._turn_start_state: dict | None = None
        for ev in events:
            self._apply_event(ev)

    def _replay(self) -> None:
        self._replay_from(copy.deepcopy(self.events))

    def _next_player(self) -> int:
        if not self.turns or self.turns[-1].leg != self.leg_index:
            return self.leg_starter
        last = self.turns[-1]
        return (last.player + 1) % len(self.players) if last.closed else last.player

    def _open_turn(self) -> Turn:
        if self.turns and not self.turns[-1].closed and self.turns[-1].leg == self.leg_index:
            return self.turns[-1]
        t = Turn(player=self._next_player(), leg=self.leg_index)
        self.turns.append(t)
        self._turn_start_state = copy.deepcopy(self.state)
        self.stats[t.player]["turns"] += 1
        return t

    def _apply_event(self, ev: dict) -> None:
        idx = len(self.events)
        self.events.append(ev)
        if self.winner is not None:
            return
        if ev["t"] == "dart":
            hit = Hit.from_dict(ev["hit"])
            turn = self._open_turn()
            result, counted, points = self.apply_dart(turn.player, hit, turn)
            turn.darts.append(TurnDart(idx, hit, ev.get("meta", {}), counted))
            st = self.stats[turn.player]
            st["darts"] += 1
            if result == DartResult.BUST:
                self.state = self._turn_start_state
                self._turn_start_state = copy.deepcopy(self.state)
                st["points"] -= turn.points
                turn.points = 0
                turn.bust = True
                turn.closed = True
                st["busts"] += 1
            else:
                turn.points += points
                st["points"] += points
                if result == DartResult.WIN:
                    turn.closed = True
                    turn.finished_leg = True
                    self.legs_won[turn.player] += 1
                    if self.legs_won[turn.player] >= self.legs_to_win:
                        self.winner = turn.player
                    else:
                        self.leg_index += 1
                        self._start_leg()
                elif len(turn.darts) >= DARTS_PER_TURN:
                    turn.closed = True
        elif ev["t"] == "next":
            if self.turns and not self.turns[-1].closed and self.turns[-1].leg == self.leg_index:
                self.turns[-1].closed = True
            else:
                # skip a whole turn (all darts missed and no dart was registered)
                t = self._open_turn()
                t.closed = True
        else:
            raise ValueError(f"Unbekanntes Ereignis {ev['t']}")

    # ------------------------------------------------------------------ public commands
    def add_dart(self, hit: Hit, meta: dict | None = None) -> dict:
        if self.winner is not None:
            raise GameOver()
        self._apply_event({"t": "dart", "hit": {"number": hit.number, "multiplier": hit.multiplier},
                           "meta": meta or {}})
        return self.turn_status()

    def end_turn(self) -> dict:
        if self.winner is not None:
            raise GameOver()
        self._apply_event({"t": "next"})
        return self.turn_status()

    def undo(self) -> dict | None:
        if not self.events:
            return None
        removed = self.events[-1]
        self.events = self.events[:-1]
        self._replay()
        return removed

    def correct(self, event_index: int, hit: Hit) -> None:
        if not (0 <= event_index < len(self.events)) or self.events[event_index]["t"] != "dart":
            raise ValueError("Kein Dart an dieser Stelle")
        ev = self.events[event_index]
        meta = dict(ev.get("meta", {}))
        if "original" not in meta:
            meta["original"] = ev["hit"]
        meta["corrected"] = True
        ev["hit"] = {"number": hit.number, "multiplier": hit.multiplier}
        ev["meta"] = meta
        self._replay()

    # ------------------------------------------------------------------ queries
    @property
    def current_turn(self) -> Turn | None:
        if self.turns and not self.turns[-1].closed and self.turns[-1].leg == self.leg_index:
            return self.turns[-1]
        return None

    @property
    def current_player(self) -> int | None:
        return None if self.winner is not None else self._next_player()

    def last_turn(self) -> Turn | None:
        return self.turns[-1] if self.turns else None

    def turn_status(self) -> dict:
        t = self.last_turn()
        return {
            "turn_closed": bool(t and t.closed),
            "bust": bool(t and t.bust),
            "leg_won": bool(t and t.finished_leg),
            "winner": self.winner,
            "darts_in_turn": len(t.darts) if t and not t.closed else 0,
        }

    def to_dict(self) -> dict:
        cur = self.current_turn
        return {
            "mode": self.mode,
            "title": self.title,
            "settings": self.settings,
            "players": [
                {"name": n, "legs": self.legs_won[i], **self.player_view(i), "stats": self._stat_view(i)}
                for i, n in enumerate(self.players)
            ],
            "current_player": self.current_player,
            "current_turn": cur.to_dict() if cur else None,
            "last_turn": self.turns[-1].to_dict() if self.turns else None,
            "turns": [t.to_dict() for t in self.turns[-30:]],
            "leg": self.leg_index + 1,
            "legs_to_win": self.legs_to_win,
            "winner": self.winner,
            "event_count": len(self.events),
            **self.extra_view(),
        }

    def _stat_view(self, i: int) -> dict:
        s = self.stats[i]
        avg = (s["points"] / s["darts"] * 3) if s["darts"] else 0.0
        return {**s, "average": round(avg, 2)}

    def serialize(self) -> dict:
        return {"mode": self.mode, "players": self.players, "settings": self.settings, "events": self.events}


class GameOver(Exception):
    pass
