"""Calls as Fireflies-style transcripts, so the same analysis runs on our games and on real Fireflies exports.

The shape follows the Fireflies API `transcript` object: id, title, date (ms), dateString, duration (minutes),
speakers, and sentences with index, speaker_name, speaker_id, text, raw_text, start_time and end_time (seconds).
"""

import re
from datetime import UTC, datetime

from .detect import Spoken
from .engine import Game
from .scenario import Scenario

WORDS_PER_SECOND = 2.5  # about 150 words a minute: normal speech


def split_sentences(text: str) -> list[str]:
    return [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]


def build(call_id: str, title: str, started_at: float, speakers: list[str], lines: list[tuple[int, str, float]]):
    """A Fireflies transcript from (speaker id, text, seconds after the start when the line begins) lines.

    Lines never overlap: a line that would start before the previous one ends waits for it.
    """
    sentences, clock = [], 0.0
    for speaker_id, text, at in lines:
        words = max(len(text.split()), 1)
        start = max(clock, at)
        duration = max(1.0, words / WORDS_PER_SECOND)
        for part in split_sentences(text):
            span = duration * len(part.split()) / words
            sentences.append(
                {
                    "index": len(sentences),
                    "speaker_name": speakers[speaker_id],
                    "speaker_id": speaker_id,
                    "text": part,
                    "raw_text": part,
                    "start_time": round(start, 2),
                    "end_time": round(start + span, 2),
                }
            )
            start += span
        clock = start
    return {
        "id": call_id,
        "title": title,
        "date": round(started_at * 1000),
        "dateString": datetime.fromtimestamp(started_at, UTC).isoformat().replace("+00:00", "Z"),
        "duration": round(clock / 60, 2),
        "speakers": [{"id": i, "name": name} for i, name in enumerate(speakers)],
        "participants": [],
        "sentences": sentences,
    }


def call_lines(scenario: Scenario, game: Game) -> list[tuple[int, str, float]]:
    """Every line of the call in order: the opening, then turn n's player line at 2n - 1 and its reply at 2n."""
    lines = [(1, scenario.character.opening, 0.0)]
    for t in game.turns:
        # The player's line ends when they send it. The character starts talking when the reply arrives.
        lines += [(0, t.player, t.sent_s - len(t.player.split()) / WORDS_PER_SECOND), (1, t.reply, t.reply_s)]
    return lines


def to_fireflies(scenario: Scenario, game: Game) -> dict:
    c = scenario.character
    title = f"Poker Face: {scenario.title} with {c.name}"
    return build(game.id, title, game.started_at, [scenario.player_label, c.name], call_lines(scenario, game))


def cites(scenario: Scenario, game: Game) -> dict[str, int]:
    """For each fact that came out and each secret that slipped, the transcript sentence where it happened.

    The sentence of that turn's line (the reply for a fact, the player's line for a secret) whose words match the
    clue, else the line's first sentence. Counted by code, so the scorecard can cite it even with no analysis.
    """
    texts = [text for _, text, _ in call_lines(scenario, game)]
    starts = [0]
    for text in texts:
        starts.append(starts[-1] + len(split_sentences(text)))

    def find(clue, line: int) -> int:
        parts = split_sentences(texts[line])
        return starts[line] + next((i for i, part in enumerate(parts) if clue.said_in(Spoken.of(part))), 0)

    # A turn number past the last line (a game saved mid-turn) has no sentence to cite, so it is left out.
    lines = {f.id: 2 * game.uncovered[f.id] for f in scenario.facts if f.id in game.uncovered}
    lines |= {s.id: 2 * game.leaked[s.id] - 1 for s in scenario.secrets if s.id in game.leaked}
    clues = {c.id: c for c in [*scenario.facts, *scenario.secrets]}
    return {i: find(clues[i], line) for i, line in lines.items() if line < len(texts)}


def unwrap(data):
    """The transcript object, whether given bare or as the API's {"data": {"transcript": ...}}."""
    for key in ("data", "transcript"):
        if isinstance(data, dict) and isinstance(data.get(key), dict):
            data = data[key]
    return data


def read_fireflies(data) -> list[dict]:
    """Sentences from a Fireflies transcript, checked before anything is spent on them."""
    data = unwrap(data)
    if not isinstance(data, dict):
        raise ValueError("This doesn't look like a Fireflies transcript: it isn't a JSON object.")
    sentences = data.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        raise ValueError("This doesn't look like a Fireflies transcript: no sentences found.")
    for s in sentences:
        if not (isinstance(s, dict) and isinstance(s.get("text"), str) and isinstance(s.get("speaker_name"), str)):
            raise ValueError("Every sentence needs at least 'speaker_name' and 'text'.")
        if not all(isinstance(s.get(k), int | float) for k in ("index", "start_time", "end_time")):
            raise ValueError("Every sentence needs a numeric 'index', 'start_time' and 'end_time'.")
    return sorted(sentences, key=lambda s: (s["index"], s["start_time"]))
