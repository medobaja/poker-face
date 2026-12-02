"""Before a briefing leaves the laptop: a leak check on every line, then one post to the team's Discord.

The check is plain Python and runs on the server every time, whatever the page already checked. A line is
sensitive when one of the player's secrets fires on it, or when it repeats a leak the analysis verified (its quote
or its summary). Figures in a sensitive line are masked. A line is removed when a secret figure, a verified leak
quote or a fact that never came out is still in it after masking. Wording that names a secret without a figure
stays readable on purpose, so the team knows what slipped.

The webhook URL is a password: it never reaches a log line, a response, the audit log or an error message.
"""

import logging
import re

import httpx

from .analyze import quoted
from .detect import SCALES, TENS, UNITS, Spoken
from .engine import Game
from .scenario import Scenario

logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs every request's full URL at INFO

DISCORD_LIMIT = 2000  # characters in one Discord message
REMOVED = "- [line removed by the leak check]"
WEBHOOK = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")

# Citations ("(sentence 26") and dates ("2026-12-26") hold numbers that aren't figures from the call.
_CITATION = r"\(sentence \d+"
_DATE = r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.]+Z?)?"
_PROTECTED = re.compile(f"{_CITATION}|{_DATE}")
_NUMBER_WORDS = "|".join(sorted([*UNITS, *TENS, "hundred", *SCALES], key=len, reverse=True))
_PLURAL_TENS = "twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties|teens"
# "the mid-twenties" is any figure from 20 to 29: close enough to a $26M floor to treat the line as sensitive.
_DECADES = {"teens": (13, 20)} | {w: (10 * n, 10 * n + 10) for n, w in enumerate(_PLURAL_TENS.split("|")[:-1], start=2)}
_FIGURE = re.compile(
    r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|mm?|mil|mln|million|bn|billion|thousand)\b)?"  # $26M, $26,000,000
    r"|\b\d[\d,]*(?:\.\d+)?(?:\s?(?:%|per\s?cent\b|k\b|mm?\b|mil\b|mln\b|million\b|bn\b|billion\b|thousand\b))?"
    rf"|\b(?:(?:low|mid|high|upper|lower)[\s-]+)?(?:{_PLURAL_TENS})\b"  # "the mid-twenties"
    rf"|\b(?:{_NUMBER_WORDS})(?:(?:\s+and\s+|\s+point\s+|[\s-]+)(?:{_NUMBER_WORDS}))*\b",  # "twenty-six million"
    re.IGNORECASE,
)


def _probe(text: str) -> Spoken:
    """The text as the detectors should read it: without citation numbers and dates."""
    return Spoken.of(_PROTECTED.sub(" ", text))


def _in_a_decade(line: str, money: list) -> str | None:
    """The first money secret whose amount falls in a decade the line names ("mid-twenties" for 26)."""
    for word in re.findall(rf"\b(?:{_PLURAL_TENS})\b", line.lower()):
        lo, hi = _DECADES[word]
        if found := next((s.id for s in money if lo <= s.amount < hi), None):
            return found
    return None


def _mask(line: str) -> str:
    """Every figure in the line becomes [redacted], except inside citations and dates."""
    out, last = [], 0
    for m in _PROTECTED.finditer(line):
        out += [_FIGURE.sub("[redacted]", line[last : m.start()]), m.group()]
        last = m.end()
    return "".join(out) + _FIGURE.sub("[redacted]", line[last:])


def leak_check(text: str, scenario: Scenario, game: Game, report: dict) -> tuple[str, list[dict]]:
    """The text with secret figures masked and unsafe lines removed, and what changed, line by line.

    Raises ValueError when a secret figure only shows up across two lines, which no single-line rule can mask.
    """
    leaks = report.get("leaks", [])
    learned = set(game.uncovered) | {c["key"] for c in report.get("facts", [])}
    hidden = [f for f in scenario.facts if f.id not in learned]
    money = [s for s in scenario.secrets if s.amount is not None]
    money_quotes = [c for c in leaks if c["key"] in {s.id for s in money}]

    lines, changes = [], []
    for n, line in enumerate(text.splitlines(), 1):
        spoken = _probe(line)
        why = (
            next((s.id for s in scenario.secrets if s.said_in(spoken)), None)
            or next((c["key"] for c in leaks if quoted(c["quote"], line) or quoted(c["value"], line)), None)
            or _in_a_decade(line, money)
        )
        clean = _mask(line) if why else line
        after = _probe(clean)
        removed = (
            next((s.id for s in money if s.said_in(after)), None)
            or next((c["key"] for c in money_quotes if quoted(c["quote"], clean)), None)
            or next((f.id for f in hidden if f.said_in(after)), None)
        )
        if removed:
            lines.append(REMOVED)
            changes.append({"line": n, "action": "removed", "id": removed})
            continue
        lines.append(clean)
        if clean != line:
            changes.append({"line": n, "action": "masked", "id": why})

    cleaned = "\n".join(lines)
    if any(s.said_in(_probe(cleaned)) for s in money):
        raise ValueError("A secret figure is split across two lines. Put it on one line, then check again.")
    return cleaned, changes


def post_discord(url: str, text: str, http: httpx.Client | None = None) -> tuple[str, str]:
    """Post the briefing to a Discord webhook once: (status, reason), with status sent, not_sent or failed.

    The reason never quotes the URL: no raise_for_status() and no str(exc), since both can carry it.
    """
    if not url:
        return "not_sent", "no webhook set"
    if not WEBHOOK.fullmatch(url):
        return "not_sent", "webhook URL looks wrong"
    payload = {
        "content": text,
        "username": "Poker Face",
        "allowed_mentions": {"parse": []},  # no @everyone or role pings from a briefing
        "flags": 4,  # no link previews
    }
    try:
        if http is None:
            with httpx.Client(timeout=10) as client:
                response = client.post(url, params={"wait": "true"}, json=payload)
        else:
            response = http.post(url, params={"wait": "true"}, json=payload)
    except Exception as exc:  # noqa: BLE001 - any failure is reported by class name only
        return "failed", type(exc).__name__
    if 200 <= response.status_code < 300:
        return "sent", ""
    return "failed", f"HTTP {response.status_code}"
