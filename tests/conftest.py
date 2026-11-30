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
