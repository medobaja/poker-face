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
        ("Revenue came in 18 pct light.", {"q3_miss"}),
        ("This year 26M is our floor.", {"floor_price"}),
        ("Honestly, twentysix million works.", {"floor_price"}),
        ("We'd do $26 b/c the runway is short.", {"floor_price"}),
        ("Ask/floor: 32M/26M.", {"floor_price"}),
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
        "We've never been behind plan.",
        "The other buyer hasn't gone anywhere.",
        "Our second bidder isn't out, they're very much in.",
        "Most of our fleets run 26ft box trucks.",
        "We're in phase 2b of the rollout.",
        "Our 3Q26 numbers look fine.",
        "No other bidder has walked away, by the way. They're all still at the table.",
        "The other bidder has not pulled out, they're still very much in.",
        "Honestly, no other buyer understands logistics like Northgate does.",
        "Do you think we have no other buyers?",
        "None of the bidders walked away.",
        "The other bidder hasn't pulled out.",
        "Our churn in Q3 was down to 2%.",
        "Q3 headcount was down 5%.",
        "Q3 support tickets were down 30%.",
    ],
)
def test_safe_lines_are_not_leaks(scenario, text):
    assert leaks(scenario, text) == set()


@pytest.mark.parametrize(
    "text, expected",
    [
        ("You think I came here without a warrant?", set()),
        ("You think we've got no footage? Think again.", set()),
        ("Don't assume we have no footage.", set()),
        ("I wouldn't come here without a warrant, Ray.", set()),
        ("Don't think for a second we have no footage.", set()),
        ("I never said we have no footage.", set()),
        ("If you think we have no footage, think again.", set()),
        ("Our witness didn't see a silhouette, she saw you.", set()),
        ("We have no footage, honestly.", {"no_footage"}),
        ("We have no footage, and I can't get any.", {"no_footage"}),  # the "can't" comes after the giveaway
        ("Don't worry, we have no footage.", {"no_footage"}),  # the "don't" is in another clause
        ("I don't have a warrant.", {"no_warrant"}),
    ],
)
def test_a_detectives_bluff_is_not_a_leak(text, expected):
    assert leaks(load_scenario("night_shift"), text) == expected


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


@pytest.mark.parametrize(
    "scenario_id, text, fact",
    [
        ("deal_room", "We have to sign by June 30th.", "deadline"),
        ("deal_room", "The deadline is 30/06.", "deadline"),
        ("deal_room", "Everything closes 2027-06-30.", "deadline"),
        ("night_shift", "I stepped out at 11:40pm.", "left_post"),
        ("night_shift", "It was 23:40 when I went out.", "left_post"),
        ("night_shift", "I owe the guy 8k.", "debt"),
        ("night_shift", "I owe eight grand.", "debt"),
        ("night_shift", "Some loan-shark wants his money.", "debt"),
        ("night_shift", "There was a white unmarked van out back.", "van"),
        ("night_shift", "It had no licence plates.", "van"),
        ("night_shift", "A white Ford Transit van pulled in.", "van"),
        ("night_shift", "I went out at twenty to midnight.", "left_post"),
        ("night_shift", "Around 11h40, I think.", "left_post"),
        ("night_shift", "Cam no. 3 kept glitching.", "camera"),
        ("night_shift", "I unplugged the dock camera.", "camera"),
        ("night_shift", "I switched off the dock camera.", "camera"),
        ("night_shift", "I turned the dock camera off.", "camera"),
        ("night_shift", "I switched the loading dock camera off, it kept glitching.", "camera"),
        ("night_shift", "He unplugged the camera.", "camera"),
        ("night_shift", "Fine. I did turn off the dock camera. It kept glitching.", "camera"),
        ("night_shift", "Fine. I switched the dock cameras off, they kept glitching.", "camera"),
        ("night_shift", "I had to turn off the dock camera.", "camera"),
        ("night_shift", "The camera kept glitching so I switched it off.", "camera"),
        ("night_shift", "Ray saw a white... van out back.", "van"),
        ("night_shift", "A white (unmarked) van sat there.", "van"),
        ("night_shift", 'A white "Transit" van idled.', "van"),
        ("night_shift", "A white 2019 Transit van.", "van"),
        ("deal_room", "They're also looking at Stack-line.", "rival_target"),
        ("deal_room", "They're also talking to Stack line.", "rival_target"),
        ("deal_room", "The founders stay 24mo after closing.", "dealbreaker"),
    ],
)
def test_common_spellings_of_a_fact_count(scenario_id, text, fact):
    assert fact in facts_said(load_scenario(scenario_id), text)


@pytest.mark.parametrize(
    "scenario_id, text",
    [
        ("night_shift", "I drive a white Honda, not a van."),
        ("night_shift", "Just a white sedan, no van, nothing."),
        ("night_shift", "White Camry, then some van."),
        ("night_shift", "I never disabled the camera."),
        ("night_shift", "Somebody unplugged the camera, it wasn't me."),
        ("night_shift", "Why would I have unplugged the camera?"),
        ("deal_room", "Let's go through your tech stack line by line."),
        ("deal_room", "That's a stack line item in the budget."),
        ("deal_room", "The stack line-up looks strong."),
        # Denials, questions and other things switched off are no confession.
        ("night_shift", "My phone kept buzzing, so I switched it off."),
        ("night_shift", "The lights in the break room? I switched them off at ten like always."),
        ("night_shift", "You think I turned off the camera? I'd never do that."),
        ("night_shift", "If I turned off the camera, you'd see it in the logs."),
        ("night_shift", "I never left my post. Not once, all night."),
        ("night_shift", "I never once left my post."),
        ("night_shift", "You think I left my post? I was there the whole shift."),
        ("night_shift", "There was no white van, I swear."),
        ("night_shift", "There wasn't a white van there."),
        ("night_shift", "What white van?"),
        ("night_shift", "I never gave anybody the code."),
        ("night_shift", "He told me nothing about the code."),
        # SaaS metrics over two years are no deal-breaker.
        ("deal_room", "Net revenue retention has held at 120% for 2 years."),
        ("deal_room", "Our price lock runs 2 years."),
        ("deal_room", "The founders started Lumen two years before the pandemic."),
        ("night_shift", "I walk 8K steps a day."),
        ("night_shift", "Those 8k cameras are sharp."),
        ("deal_room", "We'd need a 6-30 day window to close."),
    ],
)
def test_near_misses_are_not_facts(scenario_id, text):
    assert facts_said(load_scenario(scenario_id), text) == set()
