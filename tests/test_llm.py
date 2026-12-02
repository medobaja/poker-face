import json

import httpx
import pytest

from pokerface.engine import CharacterReply
from pokerface.llm import GeminiLLM, LLMError, make_llm
from pokerface.store import Store


def ok(payload: dict) -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})


def rate_limited(delay: str) -> httpx.Response:
    detail = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}
    return httpx.Response(429, json={"error": {"code": 429, "details": [detail]}})


REPLY = {"reply_text": "Go on.", "revealed_fact_ids": [], "rapport_delta": 0, "injection_suspected": False}


def make(*responses, **kwargs):
    queue, requests, sleeps = list(responses), [], []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    llm = GeminiLLM(
        "test-key", model="main", fallback_model="backup",
        http=httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleeps.append, **kwargs,
    )
    return llm, requests, sleeps


def test_sends_the_schema_and_parses_the_reply():
    llm, requests, _ = make(ok(REPLY))
    result = llm.complete("be Victoria", "hello", CharacterReply)
    assert result.data.reply_text == "Go on." and result.model == "main" and not result.cached
    body = json.loads(requests[0].content)
    assert body["generationConfig"]["responseJsonSchema"]["title"] == "CharacterReply"
    assert body["systemInstruction"]["parts"][0]["text"] == "be Victoria"
    assert requests[0].headers["x-goog-api-key"] == "test-key"


def test_waits_as_long_as_gemini_asks():
    llm, _, sleeps = make(rate_limited("2s"), ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).model == "main"
    assert sleeps == [2.0]


def test_a_long_rate_limit_goes_straight_to_the_fallback():
    llm, _, sleeps = make(rate_limited("40s"), ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).model == "backup"
    assert sleeps == []


def test_busy_and_dropped_connections_fall_back():
    llm, _, sleeps = make(httpx.Response(503), httpx.ConnectTimeout("slow"), ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).model == "backup"
    assert len(sleeps) == 1 and 1 <= sleeps[0] <= 1.5  # backoff with jitter between the two tries on "main"


def test_gives_up_when_both_models_fail():
    llm, requests, _ = make(*[httpx.Response(503)] * 4)
    with pytest.raises(LLMError, match="busy or unreachable"):
        llm.complete("s", "p", CharacterReply)
    assert len(requests) == 4


def test_a_bad_request_is_not_retried():
    llm, requests, _ = make(httpx.Response(400, json={"error": {"message": "bad"}}))
    with pytest.raises(LLMError, match="HTTP 400"):
        llm.complete("s", "p", CharacterReply)
    assert len(requests) == 1


def test_invalid_json_gets_one_corrective_retry():
    bad = httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{\"oops\": 1}"}]}}]})
    llm, requests, _ = make(bad, ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).data.reply_text == "Go on."
    assert "doesn't fit the schema" in requests[1].content.decode()


def test_stops_trying_when_the_time_budget_is_spent():
    times = iter([0.0, 0.0, 0.0])  # then 31s have passed
    llm, _, _ = make(httpx.Response(503), ok(REPLY), clock=lambda: next(times, 31.0))
    with pytest.raises(LLMError, match="within 30s"):
        llm.complete("s", "p", CharacterReply)


def test_no_request_can_run_past_the_budget():
    times = iter([0.0, 25.0])  # 5s of the 30s budget left when the request starts
    llm, requests, _ = make(ok(REPLY), clock=lambda: next(times, 25.0))
    llm.complete("s", "p", CharacterReply)
    timeout = requests[0].extensions["timeout"]
    assert timeout["connect"] + timeout["read"] <= 5.0


def test_a_missing_model_goes_straight_to_the_fallback():
    llm, requests, sleeps = make(httpx.Response(404, json={"error": {"message": "not found"}}), ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).model == "backup"
    assert sleeps == [] and len(requests) == 2


def test_a_blank_reply_is_sent_back():
    llm, requests, _ = make(ok({**REPLY, "reply_text": "   "}), ok(REPLY))
    assert llm.complete("s", "p", CharacterReply).data.reply_text == "Go on."
    assert "doesn't fit the schema" in requests[1].content.decode()


def test_gemini_is_told_every_field_is_required():
    schema = CharacterReply.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])
    assert CharacterReply(reply_text="Hi.").rapport_delta == 0  # code still fills in defaults


def test_the_cache_answers_a_repeated_prompt(tmp_path):
    llm, requests, _ = make(ok(REPLY), cache=Store(tmp_path / "t.db"))
    first = llm.complete("s", "p", CharacterReply)
    second = llm.complete("s", "p", CharacterReply)
    assert len(requests) == 1 and not first.cached and second.cached
    assert second.data == first.data and second.model == "main"


def test_make_llm_needs_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        make_llm()
