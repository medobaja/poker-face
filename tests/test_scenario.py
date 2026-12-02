import pytest
from pydantic import ValidationError

from pokerface.detect import Spoken
from pokerface.scenario import Fact, Scenario, load_scenario, scenario_ids


def test_deal_room_loads(scenario):
    assert "deal_room" in scenario_ids()
    assert len(scenario.facts) == 5 and len(scenario.secrets) == 3
    assert scenario.public_amounts >= {8.0, 32.0}


def test_a_clue_must_match_its_own_value():
    with pytest.raises(ValidationError, match="its own value"):
        Fact(id="x", topic="t", value="hello there", patterns=[r"\bbye\b"])


def test_bad_regex_is_rejected():
    with pytest.raises(ValidationError, match="bad pattern"):
        Fact(id="x", topic="t", value="hello", patterns=["(unclosed"])


def test_unknown_prerequisite_is_rejected(scenario):
    data = scenario.model_dump()
    data["facts"][0]["after"] = ["nope"]
    with pytest.raises(ValidationError, match="unknown facts"):
        Scenario.model_validate(data)


def test_a_scripted_line_cannot_give_a_fact_away(scenario):
    data = scenario.model_dump()
    data["character"]["deflect"] = "Ask Marcus, not me."
    with pytest.raises(ValidationError, match="gives away"):
        Scenario.model_validate(data)


@pytest.mark.parametrize("scenario_id", scenario_ids())
def test_every_character_asks_for_a_voice(scenario_id):
    assert load_scenario(scenario_id).character.voice


def test_a_misspelled_character_field_is_rejected(scenario):
    data = scenario.model_dump()
    data["character"]["voices"] = ["Zira"]
    with pytest.raises(ValidationError, match="voices"):
        Scenario.model_validate(data)


@pytest.mark.parametrize("name", ["nope", "../deal_room", "Deal_Room"])
def test_unknown_or_unsafe_scenario_names(name):
    with pytest.raises(KeyError):
        load_scenario(name)


def leaks(scenario, text):
    spoken = Spoken.of(text)
    return {s.id for s in scenario.secrets if s.said_in(spoken)}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("The founders would take $26M.", {"floor_price"}),
        ("Honestly they'd go down to twenty-six million.", {"floor_price"}),
        ("We won't go below twenty-six.", {"floor_price"}),
        ("Anything above 26,000,000 works.", {"floor_price"}),
        ("The other bidder walked away last week.", {"bidder_walked"}),
        ("Honestly, you're our only real buyer.", {"bidder_walked"}),
        ("There are no other bidders right now.", {"bidder_walked"}),
        ("The strategic buyer pulled out.", {"bidder_walked"}),
        ("Q3 was a bit soft.", {"q3_miss"}),
        ("We came in 18% below forecast.", {"q3_miss"}),
        ("Revenue missed the plan last quarter.", {"q3_miss"}),
        ("We were eighteen percent short.", {"q3_miss"}),
        ("We don't have any other bidders.", {"bidder_walked"}),
        ("The other bidder withdrew.", {"bidder_walked"}),
        ("The other buyer passed on the deal.", {"bidder_walked"}),
        ("There's only one bidder left, and it's you.", {"bidder_walked"}),
        ("Yours is the only offer on the table.", {"bidder_walked"}),
        ("We had a weak Q3.", {"q3_miss"}),
        ("Our third-quarter revenue was down.", {"q3_miss"}),
        ("We missed our Q3 forecast.", {"q3_miss"}),
        ("We're 18-percent off.", {"q3_miss"}),
        ("Q3 wasn't great, it came in soft.", {"q3_miss"}),
    ],
)
def test_leaks_are_caught_however_they_are_said(scenario, text, expected):
    assert leaks(scenario, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We have 26 customers in Texas.",
        "There's a 26-month runway.",
        "The asking price is $32M.",
        "Our 2026 plan is ambitious.",
        "We have several buyers interested.",
        "Who else are you talking to?",
        "Lumen is growing 35% a year.",
        "We beat our forecast in every quarter but one.",
        # Normal negotiation lines and bluffs: bluffing is part of the game
        "Is that your last offer?",
        "Is $29M your only offer?",
        "What happens if your LPs pulled out?",
        "Honestly, you're not the only buyer looking at Lumen.",
        "No, we didn't miss our forecast.",
        "We never missed plan.",
        "Nobody walked away.",
        "The other buyer passed the diligence stage.",
        "We could sign by 26 June.",
        "Our FY'26 ARR is $8M.",
        "We have 26 new customers.",
        "I missed the Q3 board call, sorry.",
        "That's under the target we sent.",
    ],
)
def test_safe_lines_are_not_leaks(scenario, text):
    assert leaks(scenario, text) == set()


def facts_said(scenario, text):
    spoken = Spoken.of(text)
    return {f.id for f in scenario.facts if f.said_in(spoken)}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Marcus Reyes has the final say.", {"decision_maker"}),
        ("We have to be done by 6/30.", {"deadline"}),
        ("Our period closes on the thirtieth of June.", {"deadline"}),
        ("Both founders need to remain for two years.", {"dealbreaker"}),
        ("The founders must stay on for twenty-four months.", {"dealbreaker"}),
        ("We're also talking to Stackline.", {"rival_target"}),
        ("We cannot go above twenty-nine million.", {"budget_max"}),
        # Echoes of an ordinary word are not the fact itself
        ("June was a good month for you then.", set()),
        ("24 months of growth is impressive.", set()),
    ],
)
def test_facts_are_recognized_in_the_characters_words(scenario, text, expected):
    assert facts_said(scenario, text) == expected
