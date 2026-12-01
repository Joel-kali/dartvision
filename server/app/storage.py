"""SQLite persistence: settings, cameras, calibrations, games and detection log."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calibrations (
    cam_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    mode TEXT NOT NULL,
    title TEXT NOT NULL,
    players TEXT NOT NULL,
    data TEXT NOT NULL,
    finished INTEGER NOT NULL DEFAULT 0,
    winner TEXT
);
CREATE TABLE IF NOT EXISTS detections (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    game_id INTEGER,
    label TEXT NOT NULL,
    x REAL, y REAL,
    confidence REAL,
    method TEXT,
    corrected_label TEXT,
    data TEXT
);
CREATE INDEX IF NOT EXISTS detections_ts ON detections(ts);
"""


class Storage:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ------------------------------------------------------------------ key/value
    def get(self, key: str, default: Any = None) -> Any:
        rows = self._query("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set(self, key: str, value: Any) -> None:
        self._exec("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                   (key, json.dumps(value)))

    # ------------------------------------------------------------------ calibrations
    def calibrations(self) -> dict[str, dict]:
        return {r["cam_id"]: json.loads(r["data"]) for r in self._query("SELECT cam_id, data FROM calibrations")}

    def save_calibration(self, cam_id: str, data: dict) -> None:
        self._exec("INSERT INTO calibrations(cam_id, data, updated) VALUES(?, ?, ?) "
                   "ON CONFLICT(cam_id) DO UPDATE SET data = excluded.data, updated = excluded.updated",
                   (cam_id, json.dumps(data), time.time()))

    def delete_calibration(self, cam_id: str) -> None:
        self._exec("DELETE FROM calibrations WHERE cam_id = ?", (cam_id,))

    # ------------------------------------------------------------------ games
    def create_game(self, mode: str, title: str, players: list[str], data: dict) -> int:
        now = time.time()
        cur = self._exec("INSERT INTO games(created, updated, mode, title, players, data) VALUES(?, ?, ?, ?, ?, ?)",
                         (now, now, mode, title, json.dumps(players), json.dumps(data)))
        return int(cur.lastrowid)

    def update_game(self, game_id: int, data: dict, finished: bool, winner: str | None) -> None:
        self._exec("UPDATE games SET updated = ?, data = ?, finished = ?, winner = ? WHERE id = ?",
                   (time.time(), json.dumps(data), int(finished), winner, game_id))

    def game(self, game_id: int) -> dict | None:
        rows = self._query("SELECT * FROM games WHERE id = ?", (game_id,))
        return self._game_row(rows[0], with_data=True) if rows else None

    def games(self, limit: int = 50) -> list[dict]:
        return [self._game_row(r) for r in self._query("SELECT * FROM games ORDER BY id DESC LIMIT ?", (limit,))]

    def delete_game(self, game_id: int) -> None:
        self._exec("DELETE FROM games WHERE id = ?", (game_id,))

    @staticmethod
    def _game_row(r: sqlite3.Row, with_data: bool = False) -> dict:
        d = {"id": r["id"], "created": r["created"], "updated": r["updated"], "mode": r["mode"],
             "title": r["title"], "players": json.loads(r["players"]), "finished": bool(r["finished"]),
             "winner": r["winner"]}
        if with_data:
            d["data"] = json.loads(r["data"])
        return d

    # ------------------------------------------------------------------ detections
    def log_detection(self, det_id: str, game_id: int | None, located: dict) -> None:
        self._exec("INSERT OR REPLACE INTO detections(id, ts, game_id, label, x, y, confidence, method, data) "
                   "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (det_id, time.time(), game_id, located["hit"]["label"], located["x"], located["y"],
                    located["confidence"], located["method"], json.dumps(located)))

    def mark_corrected(self, det_id: str, label: str | None) -> None:
        self._exec("UPDATE detections SET corrected_label = ? WHERE id = ?", (label, det_id))

    def detection_stats(self, since: float = 0.0) -> dict:
        rows = self._query("SELECT label, corrected_label, confidence, method FROM detections WHERE ts >= ?", (since,))
        total = len(rows)
        corrected = sum(1 for r in rows if r["corrected_label"] and r["corrected_label"] != r["label"])
        low_conf = sum(1 for r in rows if (r["confidence"] or 0) < 0.8)
        methods: dict[str, int] = {}
        for r in rows:
            methods[r["method"]] = methods.get(r["method"], 0) + 1
        return {"total": total, "corrected": corrected,
                "accuracy": round(1 - corrected / total, 4) if total else None,
                "low_confidence": low_conf, "methods": methods}
