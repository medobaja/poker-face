"""SQLite storage: games (with every turn) and the LLM reply cache."""

import sqlite3
import threading
import time
from pathlib import Path

from .engine import Game

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    scenario TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    state TEXT NOT NULL  -- the whole Game as JSON, turns included
);
CREATE TABLE IF NOT EXISTS llm_cache (
    key TEXT PRIMARY KEY,  -- sha256 of model, schema and full prompt
    model TEXT NOT NULL,
    response TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        # ponytail: one connection behind one lock, fine for a game on one laptop
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.executescript(SCHEMA)

    def save_game(self, game: Game) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO games (id, scenario, started_at, ended_at, state) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET ended_at = excluded.ended_at, state = excluded.state",
                (game.id, game.scenario, game.started_at, game.ended_at, game.model_dump_json()),
            )

    def load_game(self, game_id: str) -> Game | None:
        with self.lock:
            row = self.db.execute("SELECT state FROM games WHERE id = ?", (game_id,)).fetchone()
        return Game.model_validate_json(row[0]) if row else None

    def cache_get(self, key: str) -> tuple[str, str] | None:
        with self.lock:
            row = self.db.execute("SELECT model, response FROM llm_cache WHERE key = ?", (key,)).fetchone()
        return (row[0], row[1]) if row else None

    def cache_put(self, key: str, model: str, text: str) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO llm_cache (key, model, response, created_at) VALUES (?, ?, ?, ?)",
                (key, model, text, time.time()),
            )
