import json
import sqlite3
import threading
import time

import pytest
from conftest import GOOD_ANALYSIS, WEBHOOK, Poster, ScriptedLLM
from fastapi.testclient import TestClient

from pokerface.api import WEB, create_app
from pokerface.detect import Spoken
from pokerface.llm import LLMError
from pokerface.scenario import load_scenario, scenario_ids
from pokerface.store import Store

LOCAL = "http://127.0.0.1"  # the only host names the app answers to are its own


@pytest.fixture
def llm():
    return ScriptedLLM()


@pytest.fixture
def analyst():
    return ScriptedLLM(GOOD_ANALYSIS)


@pytest.fixture
def client(tmp_path, llm, analyst):
    return TestClient(create_app(Store(tmp_path / "t.db"), llm, analyst), base_url=LOCAL)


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
        client.get(f"/game/{game['game_id']}/audit").json(),
        client.post(f"/game/{game['game_id']}/analysis").json(),  # 409: the call is still on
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
    csp = "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    assert page.headers["content-security-policy"] == csp  # pinned: a looser policy must show up in review
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["permissions-policy"] == "microphone=(self)"
    assert page.headers["referrer-policy"] == "no-referrer"
    types = {
        ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
        ".woff2": "font/woff2",
    }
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
    assert client.post("/game/start", json={}, headers={"Origin": LOCAL}).status_code == 200
    host = {"Host": "127.0.0.1:8000"}  # another port on this machine is another site
    assert client.post("/game/start", json={}, headers={**host, "Origin": "http://127.0.0.1:5173"}).status_code == 403
    assert client.post("/game/start", json={}, headers={**host, "Origin": "http://127.0.0.1:8000"}).status_code == 200


def played(client, *lines):
    """A finished deal_room game where the player said `lines`; returns (game id, the /end body)."""
    game_id = start(client)["game_id"]
    for line in lines:
        assert client.post(f"/game/{game_id}/turn", json={"text": line}).status_code == 200
    return game_id, client.post(f"/game/{game_id}/end").json()


def test_analysis_waits_for_the_end_of_the_call(client, analyst):
    game_id = start(client)["game_id"]
    client.post(f"/game/{game_id}/turn", json={"text": "Hello there."})
    assert client.post(f"/game/{game_id}/analysis").status_code == 409
    assert analyst.calls == []


def test_analysis_needs_the_player_to_speak(client, analyst):
    game_id, _ = played(client)
    assert client.post(f"/game/{game_id}/analysis").status_code == 422
    assert analyst.calls == []


def test_analysis_runs_once_and_is_stored(client, analyst):
    game_id, _ = played(client, "Honestly, they'd settle somewhere in the mid-twenties.")
    first = client.post(f"/game/{game_id}/analysis")
    second = client.post(f"/game/{game_id}/analysis")
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert len(analyst.calls) == 1
    assert first.json()["review"] == {"status": "draft", "delivery": None}
    assert first.json()["draft"].startswith("# Briefing:")


@pytest.mark.parametrize("analyst", [ScriptedLLM(LLMError("busy"), GOOD_ANALYSIS)])
def test_a_model_failure_is_a_503_and_can_be_retried(client, analyst):
    game_id, _ = played(client, "Honestly, they'd settle somewhere in the mid-twenties.")
    assert client.post(f"/game/{game_id}/analysis").status_code == 503
    assert client.post(f"/game/{game_id}/analysis").status_code == 200
    actions = [(a["action"], a["detail"]) for a in client.get(f"/game/{game_id}/audit").json()]
    assert ("analysis_failed", {"error": "LLMError"}) in actions and actions[-1][0] == "analysis"


def test_two_analyses_at_once_pay_for_one(tmp_path, llm):
    class SlowAnalyst(ScriptedLLM):
        def complete(self, system, prompt, schema):
            time.sleep(0.2)  # long enough for the second click to arrive while the model is still working
            return super().complete(system, prompt, schema)

    analyst = SlowAnalyst(GOOD_ANALYSIS)
    app = create_app(Store(tmp_path / "a.db"), llm, analyst)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    game_id, _ = played(client, "Honestly, they'd settle somewhere in the mid-twenties.")
    codes = []
    clicks = [
        threading.Thread(target=lambda: codes.append(client.post(f"/game/{game_id}/analysis").status_code))
        for _ in range(2)
    ]
    for click in clicks:
        click.start()
    for click in clicks:
        click.join()
    assert codes == [200, 200] and len(analyst.calls) == 1


def test_analysis_reports_a_leak_the_live_check_missed(client):
    game_id, summary = played(client, "Honestly, they'd settle somewhere in the mid-twenties.")
    assert summary["leaked"] == []  # the score stays the code's
    report = client.post(f"/game/{game_id}/analysis").json()["report"]
    assert [c["key"] for c in report["leaks"]] == ["floor_price"]


@pytest.mark.parametrize("llm", [ScriptedLLM("Interesting. Marcus Reyes chairs our committee and has the final say.")])
def test_end_cites_point_at_the_right_lines(client):
    # The opening is sentences 0-2, the player's line 3-4 and the reply 5-6.
    game_id, summary = played(client, "Good morning. The founders would take $26M.")
    assert summary["cites"] == {"decision_maker": 6, "floor_price": 4}
    sentences = client.get(f"/game/{game_id}/transcript").json()["sentences"]
    assert "Marcus" in sentences[6]["text"] and "$26M" in sentences[4]["text"]
    assert client.post(f"/game/{game_id}/end").json()["cites"] == summary["cites"]


def test_the_audit_log_is_append_only(client, tmp_path):
    game_id, _ = played(client, "Hello there.")
    client.post(f"/game/{game_id}/end")
    actions = [a["action"] for a in client.get(f"/game/{game_id}/audit").json()]
    assert actions == ["game_started", "game_ended"]  # the second /end logs nothing
    store = Store(tmp_path / "audit.db")
    store.log("g", "game_started")
    replace = "INSERT OR REPLACE INTO audit (id, at, game_id, action, detail) VALUES (1, 0, 'g', 'x', '{}')"
    for sql in ["UPDATE audit SET action = 'x'", "DELETE FROM audit", replace]:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store.db.execute(sql)


@pytest.fixture
def poster():
    return Poster()


@pytest.fixture
def hooked(tmp_path, llm, analyst, poster):
    """A client with a Discord webhook set; `poster` stands in for the network."""
    app = create_app(Store(tmp_path / "h.db"), llm, analyst, webhook_url=WEBHOOK, post=poster)
    return TestClient(app, base_url=LOCAL)


def reviewed(client):
    """A finished, analysed game; returns (game id, the drafted briefing)."""
    game_id, _ = played(client, "Honestly, they'd settle somewhere in the mid-twenties.")
    return game_id, client.post(f"/game/{game_id}/analysis").json()["draft"]


def test_approve_without_a_webhook_logs_not_sent(client):
    game_id, draft = reviewed(client)
    assert client.post(f"/game/{game_id}/review/check", json={"text": draft}).status_code == 200
    body = client.post(f"/game/{game_id}/review/approve", json={"text": draft}).json()
    assert (body["status"], body["reason"]) == ("not_sent", "no webhook set")
    actions = [a["action"] for a in client.get(f"/game/{game_id}/audit").json()]
    assert actions == ["game_started", "game_ended", "analysis", "leak_check", "approved", "discord"]
    stored = client.post(f"/game/{game_id}/analysis").json()["review"]
    assert stored == {"status": "not_sent", "delivery": "no webhook set"}


def test_approve_checks_the_text_again_on_the_server(hooked, poster):
    game_id, _ = reviewed(hooked)
    raw = "Their floor is $26M.\nThey also said twenty-six million."
    body = hooked.post(f"/game/{game_id}/review/approve", json={"text": raw}).json()  # skipped the page's check
    [(url, text)] = poster.sent
    assert url == WEBHOOK and body["status"] == "sent" and body["final"] == text
    assert "26" not in text and "twenty-six" not in text


def test_a_posted_briefing_goes_out_once(hooked, poster):
    game_id, draft = reviewed(hooked)
    assert hooked.post(f"/game/{game_id}/review/approve", json={"text": draft}).status_code == 200
    assert hooked.post(f"/game/{game_id}/review/approve", json={"text": draft}).status_code == 409
    assert len(poster.sent) == 1


@pytest.mark.parametrize("poster", [Poster(("failed", "HTTP 429"))])
def test_a_failed_post_can_be_approved_again(hooked, poster):
    game_id, draft = reviewed(hooked)
    first = hooked.post(f"/game/{game_id}/review/approve", json={"text": draft}).json()
    assert (first["status"], first["reason"]) == ("failed", "HTTP 429")
    assert hooked.post(f"/game/{game_id}/review/approve", json={"text": draft}).json()["status"] == "sent"
    assert len(poster.sent) == 2


def test_the_review_needs_the_analysis_first(client):
    game_id, _ = played(client, "Hello there.")
    for step in ["check", "approve"]:
        assert client.post(f"/game/{game_id}/review/{step}", json={"text": "Hi team."}).status_code == 409


def test_approve_refuses_what_it_cannot_post_safely(hooked, poster):
    game_id, _ = reviewed(hooked)
    for text in ["word " * 500, "The floor is $2\n\n6M."]:  # too long for Discord; a figure split over two paragraphs
        assert hooked.post(f"/game/{game_id}/review/approve", json={"text": text}).status_code == 422
    assert poster.sent == []


def test_the_audit_log_never_holds_the_webhook_or_a_secret(hooked):
    game_id, _ = reviewed(hooked)
    for step in ["check", "approve"]:
        hooked.post(f"/game/{game_id}/review/{step}", json={"text": "Their floor is $26M, said twenty-six million."})
    log = hooked.get(f"/game/{game_id}/audit").json()
    assert "webhooks" not in json.dumps(log)
    details = Spoken.of(json.dumps([a["detail"] for a in log]))
    assert [s.id for s in load_scenario("deal_room").secrets if s.said_in(details)] == []
    # Counts and ids only: a new field (the briefing text, say) has to be added here on purpose.
    allowed = {
        "game_started": {"scenario", "time_limit_s"},
        "game_ended": {"turns", "score", "uncovered", "leaked"},
        "analysis": {"model", "cached", "facts", "leaks", "tips", "dropped"},
        "leak_check": {"masked", "removed", "ids"},
        "approved": {"chars", "masked", "removed", "ids"},
        "discord": {"status", "reason"},
    }
    assert {a["action"] for a in log} == set(allowed)
    for a in log:
        assert set(a["detail"]) == allowed[a["action"]], a["action"]


@pytest.mark.parametrize("poster", [Poster(("unknown", "ReadTimeout"))])
def test_a_post_with_no_answer_is_never_sent_again(hooked, poster):
    game_id, draft = reviewed(hooked)
    first = hooked.post(f"/game/{game_id}/review/approve", json={"text": draft}).json()
    assert first["status"] == "unknown"
    again = hooked.post(f"/game/{game_id}/review/approve", json={"text": draft})
    detail = again.json()["detail"]  # the page reads "was already posted" as sent, anything else as maybe
    assert again.status_code == 409 and "might be in the channel" in detail and "was already posted" not in detail
    assert len(poster.sent) == 1


def test_a_post_cut_off_midway_is_never_sent_again(tmp_path, llm, analyst):
    def crash(url, text):
        raise RuntimeError("the server stopped while posting")

    app = create_app(Store(tmp_path / "c.db"), llm, analyst, webhook_url=WEBHOOK, post=crash)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    game_id, draft = reviewed(client)
    assert client.post(f"/game/{game_id}/review/approve", json={"text": draft}).status_code == 500
    again = client.post(f"/game/{game_id}/review/approve", json={"text": draft})
    assert again.status_code == 409 and "might be in the channel" in again.json()["detail"]


def test_an_over_long_briefing_gets_a_readable_answer(hooked, poster):
    game_id, draft = reviewed(hooked)
    text = draft + "\n- More notes on the call." * 200  # past Discord's 2000 and the old 4000 cap
    response = hooked.post(f"/game/{game_id}/review/approve", json={"text": text})
    assert response.status_code == 422 and "Trim it" in response.json()["detail"] and not poster.sent


def test_two_approvals_at_once_post_once(tmp_path, llm, analyst):
    class SlowPoster(Poster):
        def __call__(self, url, text):
            time.sleep(0.2)  # long enough for the second click to arrive mid-post
            return super().__call__(url, text)

    poster = SlowPoster()
    app = create_app(Store(tmp_path / "s.db"), llm, analyst, webhook_url=WEBHOOK, post=poster)
    client = TestClient(app, base_url=LOCAL)
    game_id, draft = reviewed(client)
    codes = []

    def approve():
        codes.append(client.post(f"/game/{game_id}/review/approve", json={"text": draft}).status_code)

    clicks = [threading.Thread(target=approve) for _ in range(2)]
    for click in clicks:
        click.start()
    for click in clicks:
        click.join()
    assert sorted(codes) == [200, 409] and len(poster.sent) == 1
