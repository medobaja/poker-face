import pytest
from conftest import ScriptedLLM
from fastapi.testclient import TestClient

from pokerface.api import create_app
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


def test_the_brief_never_holds_hidden_values(client):
    brief = start(client)
    assert [t["topic"] for t in brief["topics"]][:2] == ["Who signs off", "Northgate's deadline"]
    assert {s["id"] for s in brief["secrets"]} == {"floor_price", "bidder_walked", "q3_miss"}
    shown = str({k: v for k, v in brief.items() if k != "game_id"})  # a random id may contain "29"
    for hidden in ["Marcus", "June", "24 months", "Stackline", "29"]:
        assert hidden not in shown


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


def test_scenarios_list(client):
    assert client.get("/scenarios").json()[0]["id"] == "deal_room"
