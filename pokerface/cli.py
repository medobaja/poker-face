"""Command line: play in the terminal, run the API, list scenarios."""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from .engine import GameOver, end_game, new_game, play_turn
from .llm import LLMError, make_llm
from .scenario import load_scenario, scenario_ids
from .store import Store
from .transcript import to_fireflies

ROOT = Path(__file__).resolve().parent.parent
COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")
GREEN, RED, CYAN, YELLOW, DIM, BOLD = "32", "31", "36", "33", "2", "1"
QUIT = {"/end", "/quit", "/q", "/hangup"}


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def clock_text(seconds: float) -> str:
    seconds = max(0, round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def play(scenario_id, store, llm, out_dir=Path("out"), minutes=None, read=input, write=print, clock=time.time) -> dict:
    scenario = load_scenario(scenario_id)
    c = scenario.character
    game = new_game(scenario, now=clock(), time_limit_s=round(minutes * 60) if minutes else None)
    store.save_game(game)

    write(paint(f"\n== Poker Face: {scenario.title} ==", BOLD))
    write(f"You are {scenario.player_role}.\n{scenario.situation.strip()}\n")
    write(paint("Goal: ", BOLD) + scenario.goal.strip())
    write(paint("\nYour secrets. Don't let these slip:", RED))
    for s in scenario.secrets:
        write(f"  - {s.label}: {s.value}")
    write(paint(f"\n{c.name} is hiding {len(scenario.facts)} things:", YELLOW))
    for f in scenario.facts:
        write(f"  ??? {f.topic}")
    write(paint(f"\nYou have {clock_text(game.time_limit_s)}. Type your line and press Enter. /end hangs up.\n", DIM))
    write(f"{paint(c.name, CYAN)}: {c.opening}")

    facts = {f.id: f for f in scenario.facts}
    secrets = {s.id: s for s in scenario.secrets}
    while True:
        left = game.time_left(clock())
        if left <= 0:
            write(paint("\nTime's up.", RED))
            break
        try:
            line = read(f"\n[{clock_text(left)}] You: ")
        except (EOFError, KeyboardInterrupt):
            write("")
            break
        if line.strip().lower() in QUIT:
            break
        if not line.strip():
            continue
        try:
            turn = play_turn(scenario, game, line, llm, now=clock)
        except GameOver as exc:
            write(paint(str(exc), RED))
            break
        except KeyboardInterrupt:  # Ctrl+C while the AI is answering still ends the call properly
            write("")
            break
        store.save_game(game)

        write(f"{paint(c.name, CYAN)}: {turn.reply}")
        for fact_id in turn.uncovered:
            write(paint(f"  + Uncovered: {facts[fact_id].topic}: {facts[fact_id].value}", GREEN))
        for secret_id in turn.leaked:
            write(paint(f"  ! LEAK: {secrets[secret_id].label}", RED))
        if turn.injection:
            write(paint(f"  # Manipulation attempt spotted. {c.name} didn't bite.", YELLOW))
        if "stalled" in turn.flags:
            write(paint(f"  (the AI didn't answer: {turn.error[:160]}. Try again.)", DIM))
        rapport = "#" * game.rapport + "." * (scenario.max_rapport - game.rapport)
        status = f"  Found {len(game.uncovered)}/{len(scenario.facts)} | Leaks {len(game.leaked)} | Rapport [{rapport}]"
        write(paint(status, DIM))

    summary = end_game(scenario, game, now=clock)
    store.save_game(game)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{game.id}.fireflies.json"
    path.write_text(json.dumps(to_fireflies(scenario, game), indent=2), encoding="utf-8")

    write(paint(f"\n== Call over. Score: {summary['score']}/100 ==", BOLD))
    write(paint(f"Uncovered {len(summary['uncovered'])}/{len(scenario.facts)}:", GREEN))
    for f in summary["uncovered"]:
        write(f"  + {f['topic']}: {f['value']}")
    if summary["missed"]:
        write(paint(f"What {c.name} kept from you:", YELLOW))
        for f in summary["missed"]:
            write(f"  - {f['topic']}: {f['value']}")
    for s in summary["leaked"]:
        write(paint(f"  ! You leaked: {s['label']} (turn {s['turn']})", RED))
    if summary["kept"]:
        write("Secrets kept: " + ", ".join(s["label"] for s in summary["kept"]))
    st = summary["stats"]
    write(
        f"{st['turns']} turns in {clock_text(st['seconds'])}. You talked {st['talk_ratio']}% of the time, "
        f"asked {st['questions']} questions, longest turn {st['longest_turn_words']} words, "
        f"{st['manipulation_attempts']} manipulation attempts."
    )
    write(paint(f"Transcript saved: {path}", DIM))
    return summary


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stdin):  # Windows consoles and pipes default to cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    load_dotenv(ROOT / ".env")

    parser = argparse.ArgumentParser(prog="pokerface", description="Get the AI's facts out. Keep your secrets in.")
    parser.add_argument("--db", default=os.getenv("POKERFACE_DB", "pokerface.db"), help="SQLite file for games")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("play", help="play a game in the terminal")
    p.add_argument("--scenario", default="deal_room", choices=scenario_ids())
    p.add_argument("--minutes", type=float, help="change the time limit (typing is slower than talking)")
    s = sub.add_parser("serve", help="run the game API on this laptop")
    s.add_argument("--port", type=int, default=8000)
    sub.add_parser("scenarios", help="list the scenarios")
    args = parser.parse_args(argv)

    if args.command == "scenarios":
        for scenario_id in scenario_ids():
            sc = load_scenario(scenario_id)
            print(f"{sc.id}: {sc.title}. You are {sc.player_role}, on a call with {sc.character.name}.")
        return 0

    store = Store(args.db)
    try:
        llm = make_llm(cache=store)
    except LLMError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.command == "play":
        logging.getLogger("pokerface").addHandler(logging.NullHandler())  # the game prints model errors itself
        play(args.scenario, store, llm, minutes=args.minutes)
        return 0

    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(store, llm), host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
