"""The game over HTTP, for the browser.

The browser gets the player's brief and the hidden *topics*, never the hidden values: a value reaches the
player only when the character says it, or on the scorecard after the call.
"""

import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

from .engine import MAX_CHARS, Game, GameOver, Turn, end_game, new_game, play_turn
from .scenario import Scenario, load_scenario, scenario_ids
from .store import Store
from .transcript import to_fireflies


class StartIn(BaseModel):
    scenario: str = "deal_room"


class TurnIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHARS)


def brief(scenario: Scenario, game: Game) -> dict:
    c = scenario.character
    return {
        "game_id": game.id,
        "scenario": scenario.id,
        "title": scenario.title,
        "player_role": scenario.player_role,
        "situation": scenario.situation.strip(),
        "goal": scenario.goal.strip(),
        "secrets": [{"id": s.id, "label": s.label, "value": s.value} for s in scenario.secrets],
        "topics": [{"id": f.id, "topic": f.topic} for f in scenario.facts],
        "character": {"name": c.name, "role": c.role},
        "opening": c.opening,
        "time_limit_s": game.time_limit_s,
        "rapport": game.rapport,
        "max_rapport": scenario.max_rapport,
    }


def turn_view(scenario: Scenario, game: Game, turn: Turn) -> dict:
    facts = {f.id: f for f in scenario.facts}
    secrets = {s.id: s for s in scenario.secrets}
    return {
        "reply": turn.reply,
        "uncovered": [{"id": i, "topic": facts[i].topic, "value": facts[i].value} for i in turn.uncovered],
        "leaked": [{"id": i, "label": secrets[i].label} for i in turn.leaked],
        "shield": turn.injection,
        "stalled": "stalled" in turn.flags,
        "rapport": game.rapport,
        "max_rapport": scenario.max_rapport,
        "time_left": round(game.time_left(time.time())),
    }


def create_app(store: Store, llm) -> FastAPI:
    app = FastAPI(title="Poker Face", version="0.1.0")
    # Local only: refuse other Host names, so a web page can't use DNS rebinding to spend the player's Gemini quota.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    # ponytail: one turn at a time across all games, fine on one laptop; per-game locks if it's ever hosted
    turn_lock = threading.Lock()

    def find(game_id: str) -> tuple[Scenario, Game]:
        game = store.load_game(game_id)
        if game is None:
            raise HTTPException(404, f"No game {game_id!r}.")
        return load_scenario(game.scenario), game

    @app.get("/scenarios")
    def scenarios() -> list[dict]:
        return [
            {"id": s.id, "title": s.title, "character": s.character.name, "player_role": s.player_role}
            for s in map(load_scenario, scenario_ids())
        ]

    @app.post("/game/start")
    def start(body: StartIn) -> dict:
        try:
            scenario = load_scenario(body.scenario)
        except KeyError:
            raise HTTPException(404, f"No scenario {body.scenario!r}.") from None
        game = new_game(scenario)
        store.save_game(game)
        return brief(scenario, game)

    @app.post("/game/{game_id}/turn")
    def turn(game_id: str, body: TurnIn) -> dict:
        with turn_lock:
            scenario, game = find(game_id)
            try:
                result = play_turn(scenario, game, body.text, llm)
            except GameOver as exc:
                raise HTTPException(409, str(exc)) from None
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            store.save_game(game)
        return turn_view(scenario, game, result)

    @app.post("/game/{game_id}/end")
    def end(game_id: str) -> dict:
        with turn_lock:
            scenario, game = find(game_id)
            summary = end_game(scenario, game)
            store.save_game(game)
        return summary

    @app.get("/game/{game_id}/transcript")
    def transcript(game_id: str) -> dict:
        scenario, game = find(game_id)
        return to_fireflies(scenario, game)

    return app
