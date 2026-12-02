"""The game over HTTP, for the browser.

The browser gets the player's brief and the hidden *topics*, never the hidden values: a value reaches the
player only when the character says it, or on the scorecard after the call. The same process serves the
page itself from `pokerface/web`, so the page and the API share one origin.
"""

import mimetypes
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .engine import MAX_CHARS, Game, GameOver, Turn, end_game, new_game, play_turn
from .scenario import Scenario, load_scenario, scenario_ids
from .store import Store
from .transcript import to_fireflies

WEB = Path(__file__).parent / "web"
# Windows can map .js to text/plain in its registry, and with nosniff the browser would then refuse the script.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self)",
    "Cache-Control": "no-cache",
}


class StartIn(BaseModel):
    scenario: str = "deal_room"
    time_limit_s: int | None = Field(None, ge=30, le=600)  # a shorter call for quick tests and demo retakes


class TurnIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHARS)


def public_brief(scenario: Scenario) -> dict:
    """What the player may read before the call: their own secrets, and only the topics of the hidden facts."""
    c = scenario.character
    return {
        "id": scenario.id,
        "title": scenario.title,
        "player_role": scenario.player_role,
        "situation": scenario.situation.strip(),
        "goal": scenario.goal.strip(),
        "secrets": [{"id": s.id, "label": s.label, "value": s.value} for s in scenario.secrets],
        "topics": [{"id": f.id, "topic": f.topic} for f in scenario.facts],
        "character": {"name": c.name, "role": c.role, "voice": c.voice},
        "opening": c.opening,
        "time_limit_s": scenario.time_limit_s,
        "start_rapport": scenario.start_rapport,
        "max_rapport": scenario.max_rapport,
    }


def brief(scenario: Scenario, game: Game) -> dict:
    return {**public_brief(scenario), "game_id": game.id, "time_limit_s": game.time_limit_s, "rapport": game.rapport}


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

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # A page on another origin (even another port on this machine) may not post here. Bodyless posts like
        # /end skip the JSON content-type check, so the Origin header is what stops a cross-site form.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
            response = JSONResponse({"detail": "Requests from other sites are refused."}, status_code=403)
        else:
            response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path in ("/docs", "/redoc"):  # FastAPI's own API docs load their scripts from a CDN
            del response.headers["Content-Security-Policy"]
        return response
    # ponytail: one turn at a time across all games, fine on one laptop; per-game locks if it's ever hosted
    turn_lock = threading.Lock()

    def find(game_id: str) -> tuple[Scenario, Game]:
        game = store.load_game(game_id)
        if game is None:
            raise HTTPException(404, f"No game {game_id!r}.")
        return load_scenario(game.scenario), game

    @app.get("/scenarios")
    def scenarios() -> list[dict]:
        """Every brief, so the player can read it before the clock starts. Starts no game."""
        return [public_brief(load_scenario(i)) for i in scenario_ids()]

    @app.post("/game/start")
    def start(body: StartIn) -> dict:
        try:
            scenario = load_scenario(body.scenario)
        except KeyError:
            raise HTTPException(404, f"No scenario {body.scenario!r}.") from None
        game = new_game(scenario, time_limit_s=body.time_limit_s)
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

    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")  # last, so the API routes win
    return app
