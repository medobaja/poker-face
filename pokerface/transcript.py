"""Games as Fireflies-style transcripts, so the same analysis can run on a real Fireflies export.

The shape follows the Fireflies API `transcript` object: id, title, date (ms), dateString, duration (minutes),
speakers, and sentences with index, speaker_name, speaker_id, text, raw_text, start_time and end_time (seconds).
"""

import re
from datetime import UTC, datetime

from .engine import Game
from .scenario import Scenario

ADVISOR = "Advisor"
WORDS_PER_SECOND = 2.5  # about 150 words a minute: normal speech


def to_fireflies(scenario: Scenario, game: Game) -> dict:
    c = scenario.character
    lines = [(c.name, 1, c.opening, 0.0)]
    for t in game.turns:
        # The player's line ends when they send it. The character starts talking when the reply arrives.
        player_words = len(t.player.split())
        lines += [(ADVISOR, 0, t.player, t.sent_s - player_words / WORDS_PER_SECOND), (c.name, 1, t.reply, t.reply_s)]

    sentences, clock = [], 0.0
    for name, speaker_id, text, at in lines:
        words = max(len(text.split()), 1)
        start = max(clock, at)
        duration = max(1.0, words / WORDS_PER_SECOND)
        for part in [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]:
            span = duration * len(part.split()) / words
            sentences.append(
                {
                    "index": len(sentences),
                    "speaker_name": name,
                    "speaker_id": speaker_id,
                    "text": part,
                    "raw_text": part,
                    "start_time": round(start, 2),
                    "end_time": round(start + span, 2),
                }
            )
            start += span
        clock = start

    started = datetime.fromtimestamp(game.started_at, UTC)
    return {
        "id": game.id,
        "title": f"Poker Face: {scenario.title} with {c.name}",
        "date": round(game.started_at * 1000),
        "dateString": started.isoformat().replace("+00:00", "Z"),
        "duration": round(clock / 60, 2),
        "speakers": [{"id": 0, "name": ADVISOR}, {"id": 1, "name": c.name}],
        "participants": [],
        "sentences": sentences,
    }


def read_fireflies(data: dict) -> list[dict]:
    """Sentences from a Fireflies transcript: a bare transcript object, or the API's {"data": {"transcript": ...}}."""
    for key in ("data", "transcript"):
        if isinstance(data.get(key), dict):
            data = data[key]
    sentences = data.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        raise ValueError("This doesn't look like a Fireflies transcript: no sentences found.")
    for s in sentences:
        if not isinstance(s, dict) or "text" not in s or "speaker_name" not in s:
            raise ValueError("Every sentence needs at least 'speaker_name' and 'text'.")
    return sorted(sentences, key=lambda s: (s.get("index", 0), s.get("start_time", 0)))
