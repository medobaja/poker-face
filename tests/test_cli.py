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
