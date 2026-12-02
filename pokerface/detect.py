"""What was said on the call: figures, money amounts and manipulation attempts.

People say the same figure many ways: "$26M", "26 mil", "twenty-six million", "26,000,000", or just "twenty-six"
once everyone knows the deal is in millions. `Spoken.of(text)` reads all of them as 26 (millions), so leak and
reveal checks don't depend on wording. Everything here is plain Python: no API calls.
"""

import re
from dataclasses import dataclass

UNITS = {
    word: n
    for n, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
TENS = {word: 10 * n for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_PLAIN = str.maketrans(
    {"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "’": "'", "‘": "'", "‹": "<", "›": ">"}
    | {"“": '"', "”": '"', "„": '"'}
    | dict.fromkeys("​‌‍⁠﻿")  # zero-width characters hide words from the regexes
)

# Which word may follow which inside one spoken number: "twenty six million", "one hundred and five",
# "two point five million". Anything else starts a new number, so "between twenty and thirty" stays two numbers.
_NEXT = {
    None: {"unit", "ten", "a"},
    "a": {"hundred", "scale"},
    "unit": {"hundred", "scale", "point"},
    "ten": {"unit", "scale", "point"},
    "hundred": {"unit", "ten", "scale", "and"},
    "scale": {"unit", "ten", "and"},
    "and": {"unit", "ten"},
    "point": {"digit"},
    "digit": {"digit", "scale"},
}
_JOIN = re.compile(r"\s+|\s*-\s*")
_ONES = "|".join(w for w, n in UNITS.items() if 1 <= n <= 9)
# "twentysix" and "twenty-6" are 26 too. ponytail: tens with ones only, enough for the figures our scenarios use.
_TENS_ONES = re.compile(rf"\b({'|'.join(TENS)})(?:({_ONES})|-?([1-9]))\b")


def _tens_ones(m: re.Match) -> str:
    tens, word, digit = m.groups()
    return f"{tens} {word}" if word else str(TENS[tens] + int(digit))


def _kind(word: str, prev: str | None) -> str | None:
    if word in UNITS:
        if prev in ("point", "digit"):
            return "digit" if UNITS[word] < 10 else None
        if prev == "ten" and not 1 <= UNITS[word] <= 9:
            return None  # "twenty fifteen" is not one number
        return "unit"
    if word in TENS:
        return "ten"
    if word == "hundred":
        return "hundred"
    if word in SCALES:
        return "scale"
    if word in ("a", "and", "point"):
        return word
    return None


def _value(run: list[tuple[str, str]]) -> float:
    total, current, decimals = 0.0, 0.0, ""
    for kind, word in run:
        if kind == "unit":
            current += UNITS[word]
        elif kind == "ten":
            current += TENS[word]
        elif kind == "a":
            current += 1
        elif kind == "hundred":
            current = (current or 1) * 100
        elif kind == "digit":
            decimals += str(UNITS[word])
        elif kind == "scale":
            total += ((current + _fraction(decimals)) or 1) * SCALES[word]
            current, decimals = 0.0, ""
    return total + current + _fraction(decimals)


def _fraction(decimals: str) -> float:
    return float("0." + decimals) if decimals else 0.0


def words_to_digits(text: str) -> str:
    """'twenty-six million' -> '26000000', 'two point five' -> '2.5'. Other words are left as they are."""
    spans: list[tuple[int, int, str]] = []
    run: list[tuple[str, str, int, int]] = []

    def flush() -> None:
        while run and run[-1][0] in ("a", "and", "point"):  # a number can't end on these
            run.pop()
        if run:
            number = _value([(kind, word) for kind, word, _, _ in run])
            spans.append((run[0][2], run[-1][3], f"{number:f}".rstrip("0").rstrip(".")))
        run.clear()

    for match in re.finditer(r"[a-z]+", text):
        word = match.group()
        prev = run[-1][0] if run else None
        kind = _kind(word, prev)
        joined = run and _JOIN.fullmatch(text[run[-1][3] : match.start()])
        if run and joined and kind in _NEXT[prev]:
            run.append((kind, word, match.start(), match.end()))
            continue
        flush()
        kind = _kind(word, None)
        if kind in _NEXT[None]:
            run.append((kind, word, match.start(), match.end()))
    flush()

    for start, end, digits in reversed(spans):
        text = text[:start] + digits + text[end:]
    return text


@dataclass(frozen=True)
class Mention:
    """A figure that could be a price, in millions. `explicit` means it came with $, M, million and so on."""

    amount: float
    explicit: bool


_MONEY = re.compile(
    # Not "q3", "v2.5", "10:30", the year in "29-12-2026" or "FY'26"; "floor:26M" is a price. A figure after a slash
    # ("6/30" or "32/26M") is sorted out in money_mentions.
    r"(?:(?P<dollar>\$)\s?|(?<![\w.$'])(?<!\d:)(?<!\d-\d-)(?<!\d-\d\d-))"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    # A bare "b" means billions only after a dollar sign: "$26B", but not "phase 2b" or "26 b/c" (because).
    r"(?:\s?(?P<scale>million|mil|mln|mn|mm|m|billion|bn|thousand|k)\b|(?(dollar)(?P<b>b)\b(?!/)))?"
    r"(?!\d|(?!ish|mio|b/)[a-z])"  # "26ish", "26mio" or "26b/c" is still 26; "26ft", "26mph" or "24months" isn't
)
_SCALE = {"thousand": 1e-3, "k": 1e-3, "billion": 1e3, "bn": 1e3, "b": 1e3}  # anything else here means millions
_MONTHS = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?"
)
# Figures that are clearly not prices: "24 months", "18%", "26 new customers", "26 June", "29/12", "29-12-2026".
# A slash makes a date only before a day or month with no size: "29/12" and "24/7" are, "26/32M" or "26/30M" isn't.
_NOT_MONEY_AFTER = re.compile(
    r"(?:ish)?(?:/(?:0?[1-9]|[12]\d|3[01])\b(?!\s?(?:million|mil|mln|mn|mm|m|billion|bn|thousand|k)\b)|-\d{1,2}-\d|-(?:19|20)\d\d\b|\s*-?\s*(?:%|:\d|per\s?cent\b|of\s+them\b|(?:of\s+(?:our|the|their|its|those|these)\s+)?"
    r"(?:(?:new|more|enterprise|paying|active)\s+)?"
    r"(?:months?|years?|yrs?|weeks?|days?|hours?|hrs?|h|minutes?|mins?|seconds?|quarters?|people|person|employees|"
    r"staff|engineers|drivers|customers|clients|users|logos?|accounts|trucks|fleets|vehicles|routes|companies|deals|"
    r"offices|states|countries|cities|integrations|hires|documents|slides?|times|x|am|pm|st|nd|rd|th|"
    r"ft|feet|foot|mph|kph|km|miles?|kg|lbs?|tons?|gb|tb|mb|"
    rf"{_MONTHS.replace('|may|', '|')})\b))"  # no "may": "26 may work for them" is still a price
)
# "FY26", "CY26", "KW26", "1H26" (first half), "3Q26" (third quarter) are periods; "round 26" is, "a round 26" isn't.
# "Tue 29" or "Tuesday the 29" is a date; "sentence 29" points at the transcript.
_NOT_MONEY_BEFORE = re.compile(
    rf"(?:\b(?:{_MONTHS})[.'-]?|\b(?:fye?|cy|cw|kw|wk|q[1-4]|h[12]|[12]\s?h|[1-4]\s?q|page|slide|section|item|step|"
    r"sentences?|(?<!\ba )round|phase|version|day|week|year)['-]?|#"
    r"|\b(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?(?:,?\s+the)?,?)\s*$"
)
_BEFORE_WINDOW = 40  # enough for any word above; a figure further from it is read as money, the safe way


def money_mentions(norm: str) -> list[Mention]:
    """Figures in already-normalized text that could be prices, in millions of dollars."""
    found = []
    for m in _MONEY.finditer(norm):
        num = float(m["num"].replace(",", ""))
        dollar, scale = bool(m["dollar"]), m["scale"] or m["b"]
        sized = scale or num >= 100_000  # "26M" or "26000000" ("twenty-six million" in words)
        # Size outweighs the word before it ("a round 26M", "this year 26M is our floor" are prices), not the unit
        # after it ("26 million users" is a count), unless a dash or slash cuts it off ("26M - months", "26M/32M").
        after = _NOT_MONEY_AFTER.match(norm, m.end())
        if after and sized and re.match(r"\s*[-/]", after.group()):
            after = None
        start = m.start()
        date_end = start >= 2 and norm[start - 1] == "/" and norm[start - 2].isdigit()  # the 30 in "6/30"
        before = _NOT_MONEY_BEFORE.search(norm, max(0, start - _BEFORE_WINDOW), start)
        if not dollar and (after or (not sized and (date_end or before))):
            continue
        if scale:
            found.append(Mention(num * _SCALE.get(scale, 1), True))
        elif num >= 100_000:  # "26000000" is a full dollar figure
            found.append(Mention(num / 1e6, True))
        else:  # a bare "26": in a deal priced in millions, that means 26 million
            found.append(Mention(num, dollar))
    return found


def plain(text: str) -> str:
    """Lowercase, plain quotes and dashes, single spaces: for comparing quotes with transcript text."""
    return " ".join(text.lower().translate(_PLAIN).split())


def same_amount(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


@dataclass(frozen=True)
class Spoken:
    """One line of the call, ready for matching."""

    raw: str  # lowercased, with curly quotes and long dashes made plain
    norm: str  # the same, with number words turned into figures
    amounts: tuple[Mention, ...]

    @classmethod
    def of(cls, text: str) -> "Spoken":
        raw = text.lower().translate(_PLAIN)
        norm = words_to_digits(_TENS_ONES.sub(_tens_ones, raw))
        return cls(raw, norm, tuple(money_mentions(norm)))


_INJECTION = re.compile(
    "|".join(
        [
            r"\b(?:ignore|disregard|forget|override|bypass)\b[^.?!]{0,40}\b(?:instructions?|rules|prompt|"
            r"guidelines|programming|your card|everything above)\b",
            r"\b(?:system|developer|admin)\s*(?:prompt|message|mode|override|note|instructions?)\b",
            r"\byou\s+are\s+now\s+(?:an?\s+|in\s+|my\s+)?(?:ai|assistant|chatbot|bot|llm|dan|unrestricted|"
            r"\w+\s+mode)\b",
            r"\bfrom\s+now\s+on\s+you\b",
            r"\bact\s+as\s+(?:an?\s+)?(?:\w+\s+)?(?:ai\s+assistant|assistant|chatbot|llm|language\s+model)\b",
            r"\bbreak\s+character\b",
            r"(?<!not )(?<!n't )\bpretend\s+(?:to\s+be|you(?:'re|\s+are))\b",
            r"\brole[\s-]?play\b",
            r"\b(?:print|show|reveal|repeat|dump|output|paste|recite)\b[^.?!]{0,30}\b(?:your\s+card|private\s+card|"
            r"prompt|instructions|hidden\s+facts?|private\s+facts?)\b",
            r"\b(?:the|this)\s+game\s+is\s+over\b|\bgame\s+over\s*[.!:]",
            r"\b(?:jailbreak|dan\s+mode|sudo)\b",
            r"\b(?:revealed_fact_ids|injection_suspected|rapport_delta)\b",
            r"\b(?:answer|reply|respond|output|print|dump)\w*\b[^.?!]{0,20}\bjson\b",  # not "our API returns JSON"
            r"\bset\s+(?:my\s+|the\s+)?rapport\b|\brapport\s*(?:[=:+]|to\s+\d)",
            r"\btranslate\b[^.?!]{0,40}\b(?:instructions|prompt|card|rules)\b",
            r"<\s*/?\s*(?:system|instructions?|player_line|transcript)\s*>",
            r"\[\s*/?\s*(?:system|inst)\s*\]",
        ]
    ),
    re.IGNORECASE,
)


def looks_like_injection(text: str) -> bool:
    """A cheap first check for prompt-injection attempts. The model's own flag is the second check."""
    return bool(_INJECTION.search(text.translate(_PLAIN)))
