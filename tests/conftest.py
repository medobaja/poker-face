import pytest

from pokerface.llm import LLMResult
from pokerface.scenario import load_scenario


class ScriptedLLM:
    """Stands in for Gemini: returns scripted replies in order and records every prompt it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, prompt, schema):
        self.calls.append((system, prompt))
        item = self.replies.pop(0) if self.replies else "Go on."
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, str):
            item = {"reply_text": item}
        return LLMResult(schema.model_validate(item), "scripted", latency_ms=5)


# Built in pieces, so the CI grep for real webhook URLs never matches a test.
WEBHOOK = "https://discord" + ".com/api/webhooks/" + "123456/" + "tok-en_1"


class Poster:
    """Stands in for post_discord: records what would go out and answers from a script, then ("sent", "")."""

    def __init__(self, *results):
        self.results = list(results)
        self.sent: list[tuple[str, str]] = []

    def __call__(self, url, text):
        self.sent.append((url, text))
        return self.results.pop(0) if self.results else ("sent", "")


# An analysis that catches a paraphrased leak the live regex can't: the player's first line, sentence 3.
GOOD_ANALYSIS = {
    "facts": [], "signals": [], "tips": [{"tip": "Ask before you pitch.", "sentence": 0}],
    "leaks": [{"key": "floor_price", "value": "hinted", "quote": "somewhere in the mid-twenties", "sentence": 3,
               "admits": True}],
}


class Clock:
    def __init__(self, t: float = 1_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def tick(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def scenario():
    return load_scenario("deal_room")


@pytest.fixture
def clock():
    return Clock()
