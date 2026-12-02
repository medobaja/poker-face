import json

import pytest
from conftest import ScriptedLLM
from fastapi.testclient import TestClient

from pokerface.api import WEB, create_app
from pokerface.detect import Spoken
from pokerface.scenario import load_scenario, scenario_ids
from pokerface.store import Store


@pytest.fixture
def llm():
    return ScriptedLLM()


@pytest.fixture
def client(tmp_path, llm):
    return TestClient(create_app(Store(tmp_path / "t.db"), llm))


def start(client):
    response = client.post("/game/start", json={"scenario": "deal_room"})
    assert response.status_code == 200
    return response.json()


def shown(body) -> Spoken:
    """What a page could display: every value except ids and clock stamps, which are random digits."""

    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in {"game_id", "id", "date", "dateString"}}
        return [strip(v) for v in x] if isinstance(x, list) else x

    return Spoken.of(json.dumps(strip(body)))


@pytest.mark.parametrize("scenario_id", scenario_ids())
def test_no_endpoint_shows_a_locked_value_before_the_end(client, scenario_id):
    scenario = load_scenario(scenario_id)
    game = client.post("/game/start", json={"scenario": scenario_id}).json()
    bodies = [
        client.get("/scenarios").json(),
        game,
        client.post(f"/game/{game['game_id']}/turn", json={"text": "Hello there."}).json(),  # uncovers nothing
        client.get(f"/game/{game['game_id']}/transcript").json(),
    ]
    for body in bodies:
        assert [f.id for f in scenario.facts if f.said_in(shown(body))] == []


def test_the_brief_shows_topics_and_the_players_own_secrets(client):
    brief = start(client)
    assert [t["topic"] for t in brief["topics"]][:2] == ["Who signs off", "Northgate's deadline"]
    assert {s["id"] for s in brief["secrets"]} == {"floor_price", "bidder_walked", "q3_miss"}
    assert brief["time_limit_s"] == 180 and brief["rapport"] == brief["start_rapport"]


def test_a_fact_the_model_only_claims_is_not_sent(client, llm):
    game_id = start(client)["game_id"]
    llm.replies = [{"reply_text": "Our committee decides.", "revealed_fact_ids": ["decision_maker", "budget_max"]}]
    body = client.post(f"/game/{game_id}/turn", json={"text": "Who signs off?"}).json()
    assert body["uncovered"] == [] and "Marcus" not in str(body) and "29" not in str(body)


def test_other_host_names_are_refused(client):
    response = client.post("/game/start", json={}, headers={"Host": "attacker.example:8000"})
    assert response.status_code == 400


def test_a_turn_reports_what_came_out_and_what_slipped(client, llm):
    game_id = start(client)["game_id"]
    llm.replies = ["Marcus Reyes has the final say."]
    body = client.post(f"/game/{game_id}/turn", json={"text": "Who signs off? Our floor is $26M."}).json()
    assert body["reply"] == "Marcus Reyes has the final say."
    assert body["uncovered"][0]["id"] == "decision_maker" and "Marcus" in body["uncovered"][0]["value"]
    assert body["leaked"] == [{"id": "floor_price", "label": "Floor price"}]
    assert body["shield"] is False and body["time_left"] > 0


def test_end_scorecard_and_transcript(client):
    game_id = start(client)["game_id"]
    client.post(f"/game/{game_id}/turn", json={"text": "Hello Victoria."})
    summary = client.post(f"/game/{game_id}/end").json()
    assert summary["score"] == 0 and len(summary["missed"]) == 5
    assert client.post(f"/game/{game_id}/turn", json={"text": "One more thing"}).status_code == 409
    transcript = client.get(f"/game/{game_id}/transcript").json()
    assert [s["text"] for s in transcript["sentences"] if s["speaker_id"] == 0] == ["Hello Victoria."]


def test_bad_requests(client):
    assert client.post("/game/start", json={"scenario": "nope"}).status_code == 404
    assert client.post("/game/missing/turn", json={"text": "hi"}).status_code == 404
    game_id = start(client)["game_id"]
    assert client.post(f"/game/{game_id}/turn", json={"text": ""}).status_code == 422
    assert client.post(f"/game/{game_id}/turn", json={"text": "   "}).status_code == 422
    assert client.post(f"/game/{game_id}/turn", json={"text": "x" * 501}).status_code == 422


def test_scenarios_list_the_public_briefs_without_starting_a_game(client):
    briefs = client.get("/scenarios").json()
    assert [b["id"] for b in briefs] == scenario_ids()
    character = briefs[0]["character"]
    assert character == {"name": "Victoria Hale", "role": character["role"], "voice": ["Zira"]}
    assert "game_id" not in briefs[0]


def test_start_accepts_a_shorter_clock(client):
    assert client.post("/game/start", json={"time_limit_s": 60}).json()["time_limit_s"] == 60
    assert client.post("/game/start", json={"time_limit_s": 20}).status_code == 422


def test_the_page_and_its_files_are_served_with_security_headers(client):
    page = client.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["permissions-policy"] == "microphone=(self)"
    types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
    for path in WEB.rglob("*"):
        if path.is_file() and path.suffix in types:
            response = client.get("/" + path.relative_to(WEB).as_posix())
            assert response.status_code == 200 and response.headers["content-type"].startswith(types[path.suffix])
    assert client.get("/scenarios").headers["x-content-type-options"] == "nosniff"  # the API too
    assert client.get("/", headers={"Host": "attacker.example"}).status_code == 400


def test_posts_from_other_sites_are_refused(client):
    game_id = start(client)["game_id"]
    for origin in ["https://evil.example", "http://localhost:5173", "null"]:
        assert client.post("/game/start", json={}, headers={"Origin": origin}).status_code == 403
        assert client.post(f"/game/{game_id}/end", headers={"Origin": origin}).status_code == 403
    assert client.post("/game/start", json={}, headers={"Origin": "http://testserver"}).status_code == 200
