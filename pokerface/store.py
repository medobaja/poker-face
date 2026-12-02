"""SQLite storage: games (with every turn), the LLM reply cache, each game's review and an append-only audit log."""

import json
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
CREATE TABLE IF NOT EXISTS reviews (
    game_id TEXT PRIMARY KEY,
    report TEXT NOT NULL,  -- the verified analysis as JSON
    draft TEXT NOT NULL,  -- the briefing code wrote from it
    final TEXT,  -- the text the player approved, after the leak check
    status TEXT NOT NULL DEFAULT 'draft',  -- draft, sent, not_sent, failed or unknown (may have posted)
    delivery TEXT,  -- why it wasn't sent, when it wasn't
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    game_id TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL  -- JSON of ids, counts and statuses: never transcript text or hidden values
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
-- INSERT OR REPLACE deletes the old row without firing the delete trigger: refuse a reused id outright.
CREATE TRIGGER IF NOT EXISTS audit_no_replace BEFORE INSERT ON audit
WHEN EXISTS (SELECT 1 FROM audit WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""
REVIEW_FIELDS = {"final", "status", "delivery"}  # what update_review may change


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

    def save_review(self, game_id: str, report: dict, draft: str) -> None:
        """Store a game's analysis and the briefing drafted from it, once."""
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO reviews (game_id, report, draft, updated_at) VALUES (?, ?, ?, ?)",
                (game_id, json.dumps(report), draft, time.time()),
            )

    def update_review(self, game_id: str, **fields) -> None:
        """Change final, status or delivery on a stored review."""
        if not fields or set(fields) - REVIEW_FIELDS:
            raise ValueError(f"Can't update review fields {sorted(fields)}")
        sets = ", ".join(f"{c} = ?" for c in fields)
        with self.lock, self.db:
            self.db.execute(
                f"UPDATE reviews SET {sets}, updated_at = ? WHERE game_id = ?", (*fields.values(), time.time(), game_id)
            )

    def load_review(self, game_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                "SELECT report, draft, final, status, delivery FROM reviews WHERE game_id = ?", (game_id,)
            ).fetchone()
        if not row:
            return None
        return {"report": json.loads(row[0]), "draft": row[1], "final": row[2], "status": row[3], "delivery": row[4]}

    def log(self, game_id: str, action: str, **detail) -> None:
        """Append to the audit log. Pass ids, counts and statuses only."""
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO audit (at, game_id, action, detail) VALUES (?, ?, ?, ?)",
                (time.time(), game_id, action, json.dumps(detail)),
            )

    def audit(self, game_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT at, action, detail FROM audit WHERE game_id = ? ORDER BY id", (game_id,)
            ).fetchall()
        return [{"at": at, "action": action, "detail": json.loads(detail)} for at, action, detail in rows]
