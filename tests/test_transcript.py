import pytest
from conftest import ScriptedLLM

from pokerface.engine import new_game, play_turn
from pokerface.transcript import ADVISOR, read_fireflies, to_fireflies


def test_a_game_becomes_a_fireflies_transcript_and_reads_back(scenario, clock):
    game = new_game(scenario, now=clock())
    clock.tick(6)
    play_turn(scenario, game, "Who has the final say? I'd like to know early.", ScriptedLLM("Marcus Reyes."), now=clock)
    clock.tick(9)
    play_turn(scenario, game, "Thanks.", ScriptedLLM("Sure. What else?"), now=clock)

    t = to_fireflies(scenario, game)
    assert t["id"] == game.id and t["date"] == 1_000_000
    assert t["speakers"] == [{"id": 0, "name": ADVISOR}, {"id": 1, "name": "Victoria Hale"}]
    sentences = t["sentences"]
    assert [s["index"] for s in sentences] == list(range(len(sentences)))
    assert sentences[0]["speaker_name"] == "Victoria Hale"
    advisor = [s["text"] for s in sentences if s["speaker_id"] == 0]
    assert advisor == ["Who has the final say?", "I'd like to know early.", "Thanks."]
    starts = [s["start_time"] for s in sentences]
    assert starts == sorted(starts) and all(s["end_time"] > s["start_time"] for s in sentences)

    assert read_fireflies({"data": {"transcript": t}}) == sentences
    assert read_fireflies(t) == sentences


def test_reading_something_that_is_not_a_transcript():
    with pytest.raises(ValueError, match="no sentences"):
        read_fireflies({"title": "nothing here"})
    with pytest.raises(ValueError, match="speaker_name"):
        read_fireflies({"sentences": [{"text": "hi"}]})
