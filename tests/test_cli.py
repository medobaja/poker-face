import json

from conftest import ScriptedLLM

from pokerface import cli
from pokerface.store import Store


def test_a_full_game_in_the_terminal(tmp_path, clock):
    lines = iter(["Who signs off on your side?", "", "/end"])
    out: list[str] = []
    summary = cli.play(
        "deal_room", Store(tmp_path / "t.db"), ScriptedLLM("Marcus Reyes has the final say."),
        out_dir=tmp_path / "out", read=lambda _prompt: next(lines), write=out.append, clock=clock,
    )
    text = "\n".join(out)
    assert summary["score"] == 20
    assert "+ Uncovered: Who signs off" in text and "Score: 20/100" in text
    files = list((tmp_path / "out").glob("*.fireflies.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["sentences"]


def test_hidden_values_are_not_printed_before_the_call_ends(tmp_path, clock):
    lines = iter(["Who signs off, and what's your top price?", "/end"])
    out: list[str] = []
    claim = {"reply_text": "Our committee decides.", "revealed_fact_ids": ["decision_maker", "budget_max"]}
    cli.play(
        "deal_room", Store(tmp_path / "t.db"), ScriptedLLM(claim), out_dir=tmp_path / "out",
        read=lambda _prompt: next(lines), write=out.append, clock=clock,
    )
    during = "\n".join(out).split("== Call over")[0]
    assert "Marcus" not in during and "$29M" not in during


def test_ctrl_c_while_the_ai_answers_still_ends_the_call(tmp_path, clock):
    out: list[str] = []
    summary = cli.play(
        "deal_room", Store(tmp_path / "t.db"), ScriptedLLM(KeyboardInterrupt()), out_dir=tmp_path / "out",
        read=lambda _prompt: "Hello?", write=out.append, clock=clock,
    )
    assert summary["stats"]["turns"] == 0 and list((tmp_path / "out").glob("*.fireflies.json"))


def test_the_clock_ends_the_call(tmp_path, clock):
    def slow_typist(_prompt):
        clock.tick(400)
        return "Sorry, I was on mute."

    out: list[str] = []
    summary = cli.play(
        "deal_room", Store(tmp_path / "t.db"), ScriptedLLM(), out_dir=tmp_path / "out",
        read=slow_typist, write=out.append, clock=clock,
    )
    assert "Time's up." in "\n".join(out) and summary["stats"]["turns"] == 0


def test_scenarios_command(capsys):
    assert cli.main(["scenarios"]) == 0
    assert "deal_room: Deal Room" in capsys.readouterr().out


def test_play_without_a_key_explains_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert cli.main(["--db", str(tmp_path / "t.db"), "play"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err


GOOD_ANALYSIS = {
    "facts": [], "signals": [], "tips": [{"tip": "Ask before you pitch.", "sentence": 0}],
    "leaks": [{"key": "floor_price", "value": "hinted", "quote": "somewhere in the mid-twenties", "sentence": 3,
               "admits": True}],
}


def test_the_analysis_after_a_game_catches_a_paraphrased_leak(tmp_path, clock):
    lines = iter(["Honestly, they'd settle somewhere in the mid-twenties.", "/end"])
    out: list[str] = []
    cli.play(
        "deal_room", Store(tmp_path / "t.db"), ScriptedLLM("Noted."), out_dir=tmp_path / "out",
        read=lambda _prompt: next(lines), write=out.append, clock=clock, analyst=ScriptedLLM(GOOD_ANALYSIS),
    )
    text = "\n".join(out)
    assert "The analysis also caught a leak: Floor price" in text and "1. Ask before you pitch." in text
    assert list((tmp_path / "out").glob("*.briefing.md"))


def test_analyze_command(tmp_path):
    from pokerface.golden import GOLDEN, ROOT, load_cases, transcript

    deal = tmp_path / "call.json"
    deal.write_text(json.dumps(transcript(load_cases([ROOT / "evals" / "example_case.json"])[0])), encoding="utf-8")
    out: list[str] = []
    assert cli.analyze_file(deal, "deal_room", None, ScriptedLLM(GOOD_ANALYSIS), tmp_path / "out", out.append) == 0
    assert (tmp_path / "out" / "call.analysis.json").exists() and (tmp_path / "out" / "call.briefing.md").exists()

    night = tmp_path / "night.json"  # with no --me, the scenario's own player name is used
    night.write_text(json.dumps(transcript(load_cases([GOLDEN / "night_shift_01.json"])[0])), encoding="utf-8")
    assert cli.analyze_file(night, "night_shift", None, ScriptedLLM({}), tmp_path / "out", out.append) == 0

    broken = tmp_path / "broken.json"
    broken.write_text("[]", encoding="utf-8")
    assert cli.analyze_file(broken, None, None, ScriptedLLM({}), tmp_path / "out", out.append) == 1
    assert "Can't analyze" in out[-1]
