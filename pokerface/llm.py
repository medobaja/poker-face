"""Gemini over REST, built for a live game on a free tier and a shaky connection.

- Structured output: Gemini gets the JSON schema, and Pydantic validates the reply (one corrective retry).
- Cache: a reply is stored under a hash of the model, schema and full prompt, so a replayed game costs 0 calls.
- Busy or rate-limited: wait as long as Gemini asks (Retry-After or RetryInfo) or back off with jitter, but never
  longer than `max_wait`. Then try the fallback model, all inside a `budget_s` time limit.
- This is the only layer that retries. If it gives up, it raises LLMError and the game says its stall line.
"""

import hashlib
import json
import os
import random
import time
from dataclasses import dataclass
from typing import Protocol

import httpx
from pydantic import BaseModel, ValidationError

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TRANSIENT = {429, 500, 502, 503, 504}  # rate-limited, busy or briefly down: worth another try
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK = "gemini-3.1-flash-lite"


class LLMError(Exception):
    """The model could not give a usable answer: network, rate limit, safety block or bad output."""


class _Transient(LLMError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Cache(Protocol):
    def cache_get(self, key: str) -> tuple[str, str] | None: ...
    def cache_put(self, key: str, model: str, text: str) -> None: ...


@dataclass(frozen=True)
class LLMResult:
    data: BaseModel
    model: str  # the model that actually answered (the fallback, if the main one was busy)
    cached: bool = False
    latency_ms: int = 0


class GeminiLLM:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        fallback_model: str | None = DEFAULT_FALLBACK,
        cache: Cache | None = None,
        http: httpx.Client | None = None,
        retries: int = 1,
        max_wait: float = 6.0,
        budget_s: float = 30.0,
        temperature: float = 0.7,
        offline: bool = False,  # answer only from the cache: replaying the evals needs no key or network
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        self.offline = offline
        self.api_key = api_key
        self.model = model
        self.fallback_model = fallback_model
        self.cache = cache
        self.http = http or httpx.Client()
        self.retries = retries
        self.max_wait = max_wait
        self.budget_s = budget_s
        self.temperature = temperature
        self.sleep = sleep
        self.clock = clock

    def complete(self, system: str, prompt: str, schema: type[BaseModel]) -> LLMResult:
        json_schema = schema.model_json_schema()
        key = hashlib.sha256(
            json.dumps([self.model, self.temperature, json_schema, system, prompt], sort_keys=True).encode()
        ).hexdigest()
        if self.cache and (hit := self.cache.cache_get(key)):
            model, text = hit
            return LLMResult(schema.model_validate_json(text), model, cached=True)
        if self.offline:
            raise LLMError("No cached reply for this prompt. Run `pokerface eval --live` to refresh the cache.")

        start = self.clock()
        contents = [{"role": "user", "parts": [{"text": prompt}]}]
        error = None
        for _ in range(2):  # first try + one corrective retry
            model, text = self._generate(system, contents, json_schema, start)
            try:
                data = schema.model_validate_json(text)
            except ValidationError as exc:
                error = exc
                contents += [
                    {"role": "model", "parts": [{"text": text}]},
                    {"role": "user", "parts": [{"text": f"That reply doesn't fit the schema: {str(exc)[:400]}\n"
                                                        "Reply again with only the corrected JSON object."}]},
                ]
                continue
            if self.cache:
                self.cache.cache_put(key, model, text)
            return LLMResult(data, model, latency_ms=round((self.clock() - start) * 1000))
        raise LLMError(f"Gemini returned invalid JSON twice: {str(error)[:300]}")

    def _generate(self, system: str, contents: list, json_schema: dict, start: float) -> tuple[str, str]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": json_schema,
                "temperature": self.temperature,
            },
        }
        error: LLMError | None = None
        for model in [self.model] + ([self.fallback_model] if self.fallback_model else []):
            for attempt in range(self.retries + 1):
                left = self.budget_s - (self.clock() - start)
                if left <= 0:
                    raise LLMError(f"Gemini didn't answer within {self.budget_s:.0f}s ({error})")
                try:
                    # Connect and read each get half of what's left, so together they never run past the budget.
                    timeout = httpx.Timeout(min(12.0, left / 2), connect=min(8.0, left / 2))
                    return model, self._post(model, body, timeout)
                except _Transient as exc:
                    error = exc
                    wait = exc.retry_after if exc.retry_after is not None else 2**attempt + random.uniform(0, 0.5)
                    if attempt == self.retries or wait > min(self.max_wait, self.budget_s - (self.clock() - start)):
                        break  # a player is waiting: don't sit out a long rate limit, try the fallback model
                    self.sleep(wait)
        raise LLMError(f"Gemini is busy or unreachable ({error})")

    def _post(self, model: str, body: dict, timeout: httpx.Timeout) -> str:
        try:
            headers = {"x-goog-api-key": self.api_key}
            response = self.http.post(GEMINI_URL.format(model=model), headers=headers, json=body, timeout=timeout)
        except httpx.TransportError as exc:  # timeouts and dropped connections
            raise _Transient(f"{model}: {type(exc).__name__}") from exc
        if response.status_code in TRANSIENT:
            raise _Transient(f"{model} HTTP {response.status_code}", _retry_after(response))
        if response.status_code == 404:  # a retired or mistyped model name: skip straight to the fallback
            raise _Transient(f"{model} not found (HTTP 404): check GEMINI_MODEL", retry_after=float("inf"))
        if response.is_error:
            raise LLMError(f"Gemini HTTP {response.status_code}: {response.text[:200]}")
        try:
            candidate = response.json()["candidates"][0]
            text = "".join(p.get("text", "") for p in candidate["content"]["parts"] if not p.get("thought"))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError(f"Gemini returned no usable answer: {response.text[:200]}") from exc
        if not text:
            raise LLMError(f"Gemini returned an empty answer (finishReason={candidate.get('finishReason')})")
        return text


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds Gemini asked us to wait, from the Retry-After header or the RetryInfo error detail."""
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        pass
    try:
        for detail in response.json()["error"]["details"]:
            if detail.get("@type", "").endswith("RetryInfo"):
                return float(detail["retryDelay"].rstrip("s"))
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def make_llm(cache: Cache | None = None, temperature: float = 0.7, offline: bool = False, **kwargs) -> GeminiLLM:
    """The configured Gemini client. The character plays at 0.7; the analyzer reads at 0 for steady answers."""
    key = os.getenv("GEMINI_API_KEY", "")
    if not key and not offline:
        raise LLMError("Set GEMINI_API_KEY in .env (free key: https://aistudio.google.com/apikey)")
    return GeminiLLM(
        key,
        model=os.getenv("GEMINI_MODEL") or DEFAULT_MODEL,
        fallback_model=os.getenv("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK) or None,
        cache=cache,
        temperature=temperature,
        offline=offline,
        **kwargs,
    )
