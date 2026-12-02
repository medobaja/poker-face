"""Scenarios are data: a character, the facts they hide, and the secrets the player must keep.

Each scenario is a TOML file in `pokerface/scenarios/`. Pacing is tuned by changing gate numbers there,
not by rewriting prompts. A new game needs a new file, not new code.
"""

import re
import tomllib
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .detect import Spoken, same_amount

SCENARIOS = Path(__file__).parent / "scenarios"
# What a sales or deal call usually reveals about the other side. Used for real calls with no scenario too.
SALES_SIGNALS = ["budget", "timeline", "decision_maker", "deal_breaker", "competition", "concerns"]


class Clue(BaseModel):
    """Something that can come up on the call: a fact the character hides, or a secret the player keeps."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    value: str = Field(min_length=1)
    amount: float | None = None  # a price in millions, caught however it is said ("$29M", "twenty-nine")
    patterns: list[str] = []  # regexes, tried on the lowercased line and on its figures-only form

    @model_validator(mode="after")
    def _check(self):
        if self.amount is None and not self.patterns:
            raise ValueError(f"{self.id}: give an amount or at least one pattern")
        for pattern in self.patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{self.id}: bad pattern {pattern!r}: {exc}") from exc
        if not self.said_in(Spoken.of(self.value)):
            raise ValueError(f"{self.id}: its own value doesn't match its amount or patterns")
        return self

    def said_in(self, spoken: Spoken) -> bool:
        if self.amount is not None and any(same_amount(m.amount, self.amount) for m in spoken.amounts):
            return True
        return any(re.search(p, spoken.raw) or re.search(p, spoken.norm) for p in self.patterns)


class Fact(Clue):
    topic: str  # what the player sees before it's uncovered, e.g. "Their top price"
    min_rapport: int = Field(0, ge=0)  # the gate: how much trust the character needs first
    after: list[str] = []  # facts that must come out first


class Secret(Clue):
    label: str  # short name for the leak banner, e.g. "Floor price"


class Character(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    role: str
    persona: str
    opening: str  # the first line of the call
    stall: str  # said when the model is unreachable, so the game never shows an error mid-call
    deflect: str  # said instead of a reply that would give away something still locked
    voice: list[str] = []  # preferred local speech voices for the browser, by name fragment; never sent to the model


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    player_role: str
    player_label: str = "Advisor"  # the player's name in transcripts and prompts
    situation: str  # what both sides know
    goal: str
    time_limit_s: int = Field(180, ge=30)
    start_rapport: int = Field(1, ge=0)
    max_rapport: int = Field(5, ge=1)
    character: Character
    facts: list[Fact] = Field(min_length=1)
    secrets: list[Secret] = []
    signals: list[str] = SALES_SIGNALS  # what the call analysis looks for, besides the hidden facts

    @model_validator(mode="after")
    def _check(self):
        ids = [c.id for c in [*self.facts, *self.secrets]]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.id}: fact and secret ids must be unique")
        facts = {f.id for f in self.facts}
        for f in self.facts:
            if missing := set(f.after) - facts:
                raise ValueError(f"{f.id}: 'after' names unknown facts {sorted(missing)}")
            if f.min_rapport > self.max_rapport:
                raise ValueError(f"{f.id}: min_rapport is above max_rapport, so it could never open")
        if self.start_rapport > self.max_rapport:
            raise ValueError("start_rapport is above max_rapport")
        c = self.character
        for line in (c.opening, c.stall, c.deflect):
            spoken = Spoken.of(line)
            if said := [x.id for x in [*self.facts, *self.secrets] if x.said_in(spoken)]:
                raise ValueError(f"the scripted line {line!r} gives away {said}")
        return self

    @property
    def public_amounts(self) -> set[float]:
        """Prices both sides already know, so the character may say them."""
        return {m.amount for m in Spoken.of(self.situation).amounts}


def scenario_ids() -> list[str]:
    return sorted(p.stem for p in SCENARIOS.glob("*.toml"))


@cache
def load_scenario(scenario_id: str) -> Scenario:
    """Load a scenario by id. Raises KeyError for an unknown id."""
    path = SCENARIOS / f"{scenario_id}.toml"
    if not re.fullmatch(r"[a-z][a-z0-9_]*", scenario_id) or not path.is_file():
        raise KeyError(scenario_id)
    return Scenario.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
