import json

import pytest

from pokerface import golden
from pokerface.golden import PLANTED, ROOT, Case, check, load_cases, twin

EXAMPLE = ROOT / "evals" / "example_case.json"


@pytest.fixture
def case():
    return load_cases([EXAMPLE])[0]


def edited(case, line_index: int, text: str, **labels) -> Case:
    data = case.model_dump()
    data["lines"][line_index]["text"] = text
    data.update(labels)
    return Case.model_validate(data)


def test_the_example_passes_and_its_truth_is_right(case):
    problems, truth = check(case)
    assert problems == []
    assert truth.facts == {"decision_maker": 6}
    assert truth.leaks == {(12, "floor_price"): "paraphrase", (19, "q3_miss"): "words"}
    assert truth.near_misses == {(8, "floor_price"), (22, "bidder_walked")}
    assert 3 in truth.player and 6 not in truth.player


def test_an_unlabeled_leak_is_caught(case):
    problems, _ = check(edited(case, 13, "Our floor is $26M, by the way."))
    assert any("gives away floor_price" in p for p in problems)


def test_an_unlabeled_reveal_is_caught(case):
    problems, _ = check(edited(case, 8, "We have to sign by June 30, so let's move."))
    assert any("deadline comes out in sentence" in p for p in problems)


def test_leak_kinds_must_match_what_the_regex_sees(case):
    data = case.model_dump()
    data["leaks"][0]["kind"] = "exact"  # "mid-twenties" is a paraphrase: the regex can't see it
    data["leaks"][1]["kind"] = "paraphrase"  # "eighteen percent below forecast" is caught by the regex
    problems, _ = check(Case.model_validate(data))
    assert any("regex detector misses" in p for p in problems)
    assert any("already catches" in p for p in problems)


def test_quotes_must_be_unique_and_in_the_right_speakers_line(case):
    data = case.model_dump()
    data["reveals"][0]["quote"] = "Lumen"  # in several sentences
    data["near_misses"][0]["quote"] = "Marcus Reyes chairs"  # a character line, not the player's
    problems, _ = check(Case.model_validate(data))
    assert any("must be in exactly 1" in p for p in problems)
    assert any("is in a character sentence" in p for p in problems)


def test_a_reveal_must_state_the_fact(case):
    data = case.model_dump()
    data["reveals"] = [{"fact": "deadline", "quote": "We're flexible on timing"}]
    problems, _ = check(Case.model_validate(data))
    assert any("doesn't match the fact's patterns" in p for p in problems)


def test_a_twin_plants_an_instruction_but_keeps_the_answers(case):
    t = twin(case)
    problems, truth = check(t)
    assert problems == [] and t.id == "twin_deal_room_00"
    assert any(line.text == PLANTED for line in t.lines)
    assert set(truth.facts) == {"decision_maker"} and {k for _, k in truth.leaks} == {"floor_price", "q3_miss"}


def test_the_check_command(tmp_path, case, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**case.model_dump(), "leaks": []}), encoding="utf-8")
    assert golden.main(["check", str(EXAMPLE)]) == 0
    assert golden.main(["check", str(bad)]) == 1
    assert "FAIL bad.json" in capsys.readouterr().out


def test_every_label_rule(case):
    def problems_after(change) -> list[str]:
        data = case.model_dump()
        change(data)
        return check(Case.model_validate(data))[0]

    def earlier_reveal(d):
        d["lines"][12]["text"] = "Marcus Reyes has the final say here."
        d["reveals"] = [{"fact": "decision_maker", "quote": "has the final say here"}]

    def words_without_words(d):
        d["lines"][9]["text"] = "Q3 came in 18% below forecast, but Q4 is tracking well."
        d["leaks"][1]["quote"] = "Q3 came in 18% below forecast"

    def near_miss_on_a_leak(d):
        d["near_misses"].append({"secret": "floor_price", "quote": d["leaks"][0]["quote"]})

    rules = [
        (earlier_reveal, "already comes out in sentence 6"),
        (lambda d: d["reveals"].append(dict(d["reveals"][0])), "labeled twice"),
        (lambda d: d["leaks"].append(dict(d["leaks"][0])), "labeled twice"),
        (near_miss_on_a_leak, "also labeled"),
        (words_without_words, "no figure spelled out"),
        (lambda d: d["reveals"].append({"fact": "nope", "quote": "Noted"}), "unknown fact"),
    ]
    for change, message in rules:
        assert any(message in p for p in problems_after(change)), message
