"""Before a briefing leaves the laptop: a leak check on every line, then one post to the team's Discord.

The check is plain Python and runs on the server every time, whatever the page already checked. It reads each line
the way Discord will show it, so Markdown marks, links, invisible characters and look-alike digits ("²⁶", "②⑥")
don't hide a figure. A line is sensitive when one of the player's secrets fires on it, or when it repeats a leak the
analysis verified (its quote, or its summary when that is specific). Figures in a sensitive line are masked, and so
are the figures on every line of a thought wrapped over several lines when the thought as a whole is sensitive. A line
is removed when a secret figure, a verified leak quote or a fact that never came out is still in it after masking.
Wording that names a secret without a figure stays readable on purpose, so the team knows what slipped.

The webhook URL is a password: it never reaches a log line, a response, the audit log or an error message.
"""

import logging
import re
import unicodedata

import httpx

from .analyze import quoted
from .detect import SCALES, TENS, UNITS, Spoken
from .engine import Game
from .scenario import Scenario

logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs every request's full URL at INFO

REMOVED = "- [line removed by the leak check]"
WEBHOOK = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")

# Discord shows "[text](https://...)" as its text, with the URL a hover or click away, so both are read. A bracket
# pair without a real URL ("[their number](26M)") shows as typed.
_LINK = re.compile(r"\[([^\[\]\n]*)\]\(<?(https?://[^\s<>)]*)>?\)")
# A URL is read as its words ("floor-26M", "floor26M", "/stackline"), never as figures inside an ID like "b7e29c41"
# (no figure is split from the letters after it), and never masked (a broken link helps nobody): a secret in a URL
# removes the line.
_URL = re.compile(r"https?://[^\s<>()\[\]]+")
_URL_SPLIT = re.compile(rf"({_URL.pattern})")
_URL_WORD_BREAK = re.compile(r"[.:?=&#%+~_-]+")
_URL_NUMBER = re.compile(r"(?<![\w.])\d+(?!\w)")  # "/q3-came-in-18-below": a number standing alone, not inside an ID
# A mark inside a word: paired marks vanish on screen ("2**6**M", "~~26M~~", "2||6||M" all show 26M), a lone one stays
# ("Marcus`s", "floor_twenty-six_million", "|Marcus||Reyes|"). Every line is read both ways, marks deleted and marks
# as spaces, and counts as sensitive if either reading is.
_INNER_MARKS = re.compile(r"(?<=\w)(?:[*_~`]|\|\|)+(?=\w)")
_READINGS = ("", " ")
_MARKS = re.compile(r"[*_~`|]+")
# A citation ("(sentence 26:" or "(sentence 26)") holds a number that isn't a figure from the call. Only that exact
# shape is spared, so "(sentence 26 million)" or "(sentence 26000000)" is still read.
# ponytail: a bare "(sentence 26)" is spared even when 26 is the secret; it reads as a citation, not a price.
_CITATION = r"\(sentence \d{1,3}(?=[:)])"
_LIST_NUMBER = r"^\s*[1-9][.)](?=\s)"  # a numbered tip's own "1."; ponytail: items 10 and up are read as figures
_NUMBER_WORDS = "|".join(sorted([*UNITS, *TENS, "hundred", *SCALES], key=len, reverse=True))
_PLURAL_TENS = "twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties|teens"
# "the mid-twenties" or "the mid-20s" is any figure from 20 to 29: close enough to a $26M floor to treat the line as
# sensitive. The digit form needs a word before it, so "a 20s pause" stays a pause.
_DECADES = {"teens": (13, 20)} | {w: (10 * n, 10 * n + 10) for n, w in enumerate(_PLURAL_TENS.split("|")[:-1], start=2)}
_DECADE = re.compile(rf"\b(?:(?P<word>{_PLURAL_TENS})|(?:the|low|mid|high|upper|lower)[\s-]+(?P<tens>[1-9]0)\s?'?s)\b")
_FIGURE = re.compile(
    # A comma joins digits ("26,000,000"); one before a space ("26, firm") stays in the text.
    r"\$\s?\d(?:,?\d)*(?:\.\d+)?(?:\s?(?:k|mm?|mil|mln|million|bn?|billion|thousand)\b(?!/))?"  # $26M, not "b/c"
    rf"|\b(?:(?:low|mid|high|upper|lower)[\s-]+)?(?:{_PLURAL_TENS}|[1-9]0'?s)\b"  # "the mid-twenties", "mid-20s"
    r"|(?:(?<![^\W_])\d|(?<=[^\W\d_])\d(?=\d))(?:,?\d)*(?:\.\d+)?"  # 26,000,000, _26_, or glued like floor26M
    r"(?:\s?(?:%|per\s?cent\b|k\b|mm?\b|mil\b|mln\b|million\b|bn?\b(?!/)|billion\b|thousand\b))?"
    rf"|(?<![^\W_])(?:{_NUMBER_WORDS})(?:(?:\s+and\s+|\s+point\s+|[\s-]*)(?:{_NUMBER_WORDS}))*(?![^\W_])",  # twentysix
    re.IGNORECASE,
)
# "floor26M" or "T26000000": a figure glued to a word. Two digits or more, so names like "Q3" stay names.
# ponytail: a one-digit secret glued to a word ("floor3M") still slips; widen this if a scenario has one.
_GLUED = re.compile(r"(?<=[^\W\d_])(?=\d\d)")
_APART = re.compile(r"(?<=\d)(?=[^\W\d_])")  # "26ish", "11:40pm", "8k": a figure with a word glued after it
# Lines that carry on the one before stay one thought; a bullet, table row, heading, numbered item (masked or not),
# blank line, the start or end of a quote, or a finished sentence begins a new one ("...for two years" then "- The
# founders..." are two thoughts). A "||spoiler||" isn't a table row. A ">>> " quote runs to the end of the message, so
# its lines read like a paragraph.
_BLOCK_START = re.compile(r"\s*(?:[-*+]\s|\|(?!\|)|#{1,6}\s|(?:\d{1,3}|\[redacted\])[.)]\s|$)")
_QUOTE = re.compile(r"^\s*>(?!>>)\s?")
_SENTENCE_END = re.compile(r"(?:(?<!\.)\.|[!?])[\"')\]*_~`|]*\s*$")  # "...last week." or '?"', not "white..."
_DIGIT_BREAK = re.compile(r"(?<=\d)\s*\n\s*(?=\d)")  # "$2\n6M" (a list's "6." is spared before the lines are joined)
_LINE_BREAK = re.compile(r"\s*\n\s*")


def _unhide(text: str, glue: str = "", links: bool = True) -> str:
    """The line as Discord shows it: look-alike digits made plain ("²⁶" and "②⑥" are 26), invisible characters
    dropped, marks inside a word replaced by `glue`, and links as their text, with each URL read at the end of the
    line (or links left as typed, for masking)."""
    # NFKC turns "…" into "...", which would end a sentence for the patterns and break word-for-word quotes.
    text = "…".join(unicodedata.normalize("NFKC", part) for part in text.split("…")).replace("−", "-")
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # soft hyphens, zero-width characters
    if links:
        text = _LINK.sub(r"\1", text) + "".join(f" {m[2]}" for m in _LINK.finditer(text))
    return _INNER_MARKS.sub(glue, text)


def _keep(date: str | None) -> re.Pattern:
    """Numbers to leave alone: citations, a list's own numbers, and the briefing's own date. Any other date is read
    like any text."""
    own_date = rf"|(?<!\d){re.escape(date)}(?!\d)" if date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else ""
    return re.compile(f"{_CITATION}|{_LIST_NUMBER}{own_date}")


def _probe(text: str, keep: re.Pattern, glue: str = "") -> Spoken:
    """The text as the detectors should read it: as Discord shows it, without the numbers `keep` spares, with
    Markdown marks as spaces, and with figures set apart from the words they're glued to (outside URLs)."""
    parts = [_MARKS.sub(" ", part) for part in _URL_SPLIT.split(keep.sub(" ", _unhide(text, glue)))]
    read = [_GLUED.sub(" ", _URL_WORD_BREAK.sub(" ", p) if i % 2 else _APART.sub(" ", p)) for i, p in enumerate(parts)]
    return Spoken.of("".join(read).lower())


def _probes(text: str, keep: re.Pattern) -> list[Spoken]:
    return [_probe(text, keep, glue) for glue in _READINGS]


def _continues(prev: str, line: str) -> bool:
    """The line carries on the sentence the line before it left open, in the same paragraph or quote."""
    a, b = _QUOTE.match(prev), _QUOTE.match(line)
    body = prev[a.end() if a else 0 :]
    if bool(a) != bool(b) or not body.strip() or _SENTENCE_END.search(body):
        return False
    return not _BLOCK_START.match(line[b.end() if b else 0 :])


def _across(lines: list[str], keep: re.Pattern, thoughts: bool) -> list[Spoken]:
    """The lines read as one text, every way a reader may join them: marks deleted or as spaces, and digits glued
    ("$2\\n6M") or apart ("twenty\\nsix million"). Links show as their text, so the words around a link read on;
    the URLs are read after the text. With `thoughts`, a new bullet, heading, item, quote or paragraph starts a new
    sentence, so a hidden fact is only read within one thought."""
    urls = "".join(f" {m[2]}" for line in lines for m in _LINK.finditer(line))
    views = []
    for glue in _READINGS:
        bodies = [
            keep.sub(" ", _unhide(_LINK.sub(r"\1", _QUOTE.sub("", line, count=1)), glue, links=False)) for line in lines
        ]
        text = bodies[0] if bodies else ""
        for prev, line, body in zip(lines, lines[1:], bodies[1:], strict=False):
            # " . " ends the sentence without making "white." and "Vans" into the "white.. vans" of an ellipsis.
            text += ("\n" if not thoughts or _continues(prev, line) else " . \n") + body
        views += [_probe(_LINE_BREAK.sub(" ", t) + urls, keep, glue) for t in (_DIGIT_BREAK.sub("", text), text)]
    return views


def _figure_in_url(line: str) -> bool:
    """A number standing alone in one of the line's URLs ("/q3-came-in-18-below-forecast"): masking never reaches
    inside a URL, so a sensitive line holding one is removed."""
    return any(_URL_NUMBER.search(Spoken.of(_URL_WORD_BREAK.sub(" ", url)).norm) for url in _URL.findall(line))


def _in_a_decade(raw: str, money: list) -> str | None:
    """The first money secret whose amount falls in a decade the line names ("the mid-twenties" for 26)."""
    for m in _DECADE.finditer(raw):
        lo, hi = _DECADES[m["word"]] if m["word"] else (int(m["tens"]), int(m["tens"]) + 10)
        if found := next((s.id for s in money if lo <= s.amount < hi), None):
            return found
    return None


def _redact(m: re.Match) -> str:
    # ponytail: a lone "one" ("the only one at the table") is never a secret figure in our scenarios, so it stays.
    return m.group() if m.group().lower() == "one" else "[redacted]"


def _mask(line: str, keep: re.Pattern) -> str:
    """Every figure in the line becomes [redacted], except the numbers `keep` spares and anything inside a URL."""
    out, last = [], 0
    for m in re.finditer(f"(?:{keep.pattern})|{_URL.pattern}", line):
        out += [_FIGURE.sub(_redact, line[last : m.start()]), m.group()]
        last = m.end()
    return "".join(out) + _FIGURE.sub(_redact, line[last:])


def _masked(line: str, keep: re.Pattern) -> str:
    """The line with its figures masked. The line as typed comes first, so no mark, link or look-alike character
    changes; only when a figure would still show on screen ("²⁶M", "2**6**M" read one way or the other) is the line
    masked as Discord shows it."""
    for text in (line, *(_unhide(line, glue, links=False) for glue in _READINGS)):
        clean = _mask(text, keep)
        if all(_mask(shown, keep) == shown for shown in (_unhide(clean, glue, links=False) for glue in _READINGS)):
            break
    return clean


def _repeats(leak: dict, shown: str) -> bool:
    """The text repeats a verified leak: its quote, or its summary when that is specific enough to tell apart."""
    value = leak["value"]
    # "Walked away" alone is too common; "Six under ask" names a figure.
    specific = len(value.split()) >= 4 or any(c.isdigit() for c in Spoken.of(value).norm)
    return quoted(leak["quote"], shown) or (specific and quoted(value, shown))


def _shown(lines: list[str], glue: str) -> str:
    return " ".join(_unhide(_QUOTE.sub("", line, count=1), glue) for line in lines)


def leak_check(text: str, scenario: Scenario, game: Game, report: dict) -> tuple[str, list[dict]]:
    """The text with secret figures masked and unsafe lines removed, and what changed, line by line.

    Raises ValueError when a secret only shows up across lines that can't be masked (a figure split over two
    bullets, or a hidden fact wrapped in two), which no single-line rule can fix.
    """
    keep = _keep(report.get("date"))
    leaks = report.get("leaks", [])
    learned = set(game.uncovered) | {c["key"] for c in report.get("facts", [])}
    hidden = [f for f in scenario.facts if f.id not in learned]
    money = [s for s in scenario.secrets if s.amount is not None]
    money_quotes = [c for c in leaks if c["key"] in {s.id for s in money}]

    def sensitive(views: list[Spoken], lines: list[str]) -> str | None:
        return (
            next((s.id for s in scenario.secrets for v in views if s.said_in(v)), None)
            or next((c["key"] for c in leaks for g in _READINGS if _repeats(c, _shown(lines, g))), None)
            or next((found for v in views if (found := _in_a_decade(v.raw, money))), None)
        )

    def removal(line: str) -> str | None:
        views = _probes(line, keep)
        return (
            next((s.id for s in money for v in views if s.said_in(v)), None)
            or next((c["key"] for c in money_quotes for g in _READINGS if quoted(c["quote"], _unhide(line, g))), None)
            or next((f.id for f in hidden for v in views if f.said_in(v)), None)
        )

    rows = text.splitlines()
    why = [sensitive(_probes(row, keep), [row]) for row in rows]
    # A thought wrapped over several lines ("came in 18\n  percent below forecast") is sensitive as a whole, so the
    # figures on every one of its lines are masked.
    start = 0
    for end in range(1, len(rows) + 1):
        if end == len(rows) or not _continues(rows[end - 1], rows[end]):
            block = rows[start:end]
            if len(block) > 1 and (found := sensitive(_across(block, keep, thoughts=False), block)):
                why[start:end] = [reason or found for reason in why[start:end]]
            start = end

    lines, changes = [], []
    for n, (line, reason) in enumerate(zip(rows, why, strict=True), 1):
        clean = _masked(line, keep) if reason else line
        if removed := removal(clean) or (reason if reason and _figure_in_url(clean) else None):
            lines.append(REMOVED)
            changes.append({"line": n, "action": "removed", "id": removed})
            continue
        lines.append(clean)
        if clean != line:
            changes.append({"line": n, "action": "masked", "id": reason})

    # A figure is read across any break ("$2\n\n6M"); a hidden fact only within one thought ("white\nvan", not one
    # bullet's end and the next bullet's start).
    if any(s.said_in(v) for s in money for v in _across(lines, keep, thoughts=False)) or any(
        f.said_in(v) for f in hidden for v in _across(lines, keep, thoughts=True)
    ):
        raise ValueError("A secret is split across two lines. Put it on one line, then check again.")
    return "\n".join(lines), changes


def post_discord(url: str, text: str, http: httpx.Client | None = None) -> tuple[str, str]:
    """Post the briefing to a Discord webhook once: (status, reason), with status sent, not_sent, failed or unknown.

    failed means Discord never got it (no connection, or it refused with a 4xx), so it is safe to try again. unknown
    means the request may have gone out (no answer, a dropped connection, a 5xx): it may have posted, so it must
    not be sent again on its own. The reason never quotes the URL: no raise_for_status() and no str(exc), since
    both can carry it.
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
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
        return "failed", type(exc).__name__  # never reached Discord
    except Exception as exc:  # noqa: BLE001 - reported by class name only
        return "unknown", type(exc).__name__  # anything after connecting: it may have landed
    if 200 <= response.status_code < 300:
        return "sent", ""
    if response.status_code >= 500:
        return "unknown", f"HTTP {response.status_code}"  # Discord can fail after posting it
    return "failed", f"HTTP {response.status_code}"
