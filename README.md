<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/symbol-on-dark.svg">
  <img src="docs/brand/symbol-on-light.svg" width="72" height="72" alt="Poker Face logo">
</picture>

# Poker Face

**A voice game against an AI character who hides facts. Get them out without giving away your own secrets.**

[![tests](https://github.com/medobaja/poker-face/actions/workflows/tests.yml/badge.svg)](https://github.com/medobaja/poker-face/actions/workflows/tests.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB)
![Gemini free tier](https://img.shields.io/badge/Gemini-free%20tier-1A73E8)
[![MIT license](https://img.shields.io/badge/license-MIT-3DA639)](LICENSE)

Under the hood: guardrails enforced in code, a post-call analysis where every claim must quote the transcript, evals that run in CI, and your approval before anything leaves your computer.

<p align="center">
  <img src="docs/media/hero.gif" width="960" alt="A Deal Room call: cards flip as Victoria gives facts up, a prompt injection hits the shield, a slip flashes LEAKED, the room turns red in the last seconds, then the showdown and the cited scorecard.">
</p>

<sub>Recorded in the real game. Victoria's replies come from a live Gemini game, replayed from the game's reply cache for the recording.</sub>
<!-- VIDEO: the link to the 60-second demo goes here once it's uploaded. -->

## At a glance

| What it shows | Proof | Where |
|---|---|---|
| Guardrails in code, not in the prompt | 0 hidden values shown across 20 manipulation attacks | `pokerface/engine.py` |
| Answers you can check | Code checked 214 analyzer claims: it dropped 1, and 100% of the rest quote the sentence they cite | `pokerface/analyze.py` |
| Catches a secret you give away, even in other words | All 38 labeled leaks caught, 16 of them paraphrased; 7 of 48 bluffs and near misses still flagged | `pokerface/detect.py`, `pokerface/analyze.py` |
| A human in the loop | The after-call summary (the briefing) is leak-checked on the server and posts to your team's Discord only after you approve | `pokerface/review.py` |
| Evals that run in CI with no key | Every model answer is replayed from a committed cache | `pokerface/evals.py`, `evals/` |
| Fast on a free tier | Replies in 0.98 s (p50) over 27 live turns of my test games | `pokerface/llm.py` |

## The game

You have three minutes on a call. Two scenarios run on the same engine:

- **Deal Room.** You advise the founders selling Lumen Freight. Victoria Hale, a private-equity buyer, hides five things: who signs off, her deadline, her deal-breaker, who else she's looking at, and her top price. You hide three: your client's floor price, that the other bidder walked away, and a bad quarter.
- **Night Shift.** You're a detective questioning Ray Dolan, the guard on duty the night a pallet of insulin disappeared. He hides five things. You hide how thin your case is: no footage, a witness who saw no face, and no warrant.

Talk with push-to-talk (hold SPACE) or type. The character answers out loud. Each fact you get out flips a card; each secret you let slip flashes red. When the clock runs out, the showdown turns every card over and a scorecard explains what happened, line by line.

<table>
  <tr>
    <td width="50%"><img src="docs/media/title-screen.png" alt="The title screen with the Deal Room and Night Shift case files."></td>
    <td width="50%"><img src="docs/media/call-leak.png" alt="A Deal Room call: three facts uncovered, and the floor-price card flashing LEAKED."></td>
  </tr>
  <tr>
    <td>Pick a call. Both scenarios run on the same engine.</td>
    <td>Three facts are out. One slip, and your floor price flashes red.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/media/showdown-scorecard.png" alt="The scorecard: 3 of 5 out, 1 leak, with a cited transcript line lit up."></td>
    <td width="50%"><img src="docs/media/review-leak-check.png" alt="The briefing review: the draft beside the leak-checked text, with the floor price replaced by [redacted]."></td>
  </tr>
  <tr>
    <td>The scorecard. Click a time stamp to see the line it quotes.</td>
    <td>The leak check masks the floor price before you approve the briefing.</td>
  </tr>
</table>

## How it works

```mermaid
flowchart TD
    P["You: voice or text"] --> T["POST /game/:id/turn"]
    T --> S["Shield: injection and leak checks"]
    S --> G["Fact gates from the scenario file:<br/>trust and order decide what may be said"]
    G --> M["Gemini Flash-Lite<br/>sees only the values that are unlocked"]
    M --> V["Code checks the reply:<br/>facts uncovered, invented prices, locked values"]
    V --> P
    E["The call ends:<br/>clock at zero or ESC twice"] --> AN["Analyzer: one Gemini call"]
    AN --> C["Citation check:<br/>every claim must quote its sentence"]
    C --> SC["Scorecard and briefing draft"]
    SC --> LC["Server leak check:<br/>mask or remove secret lines"]
    LC --> H{"You approve"}
    H --> LC2["Leak check again on the server"]
    LC2 --> D["Discord"]
    T -.-> DB[("SQLite: games, reply cache,<br/>append-only audit log")]
    LC2 -.-> DB
```

- **Code decides what the character may say. The model only decides how.** Each hidden fact has a gate in the scenario file: how much trust the character needs, and which facts must come out first. A value goes into the character's prompt only once its gate opens, so no prompt trick can pull out a value the model was never given.
- **The game knows the truth.** A fact counts as uncovered only when code finds its value in the reply. The model's own report is just a cross-check.
- **Leaks are caught in many wordings.** "$26M", "twenty-six million", "26 mil" and "we won't go below twenty-six" all count. "26 months", "26ft trucks", "FY26" and "Tuesday the 26th" don't. A bluff, a denial or a question ("nobody walked away", "you think I came without a warrant?") is not a leak: bluffing is part of the game.
- **Prompt-injection defense.** Your lines are fenced off as data. A regex and the model both watch for manipulation, and trying it costs you trust.
- **Fewer invented prices.** If the character names a dollar figure that isn't on its card or said on the call, the reply is redone once. If the redo still has one, it's shown and flagged. A reply that would give away a locked fact is never shown.
- **Built for a free tier and a shaky connection.** Replies are cached. When Gemini is busy, the game waits as long as Gemini says to (up to a limit), then tries a fallback model. If all else fails, the character says "give me a second" instead of the game showing an error.
- **Scenarios are data.** Night Shift is one TOML file, with no new code.

## After the call

One Gemini call reads the numbered transcript and returns the facts that came out, signals set by each scenario (like concerns, next steps or contradictions), every sentence where you gave a secret away, and three coaching tips. Code checks the answer before you see it:

- **The quote is the evidence.** A fact or leak survives only if its quote really appears in a sentence by the right speaker. On the scorecard, click a claim's time stamp and the transcript jumps to that line.
- **Bluffs are judged, not guessed.** The model lists every sentence that touches a secret and says whether it *admits* the secret. Only admissions count as leaks.
- **Two leak layers.** The regex runs live during the call and costs nothing. The analyzer catches what a regex can't, like "somewhere in the mid-twenties".
- **The briefing is built by code** from verified claims and counted numbers (talk ratio, questions, longest monologue). The only model-written text is the short summary next to each checked quote, and the coaching tips, which are labeled "suggested by the model".
- **Nothing leaves without you.** The draft goes through a leak check on the server: secret figures are masked, and a line that still gives a secret away is removed. You read the result and press Approve. Only then does it post to Discord. Every step lands in an append-only audit log.
- **It also reads real call transcripts.** `pokerface analyze` takes a Fireflies transcript export. (The evals use synthetic calls only.)

## Evals

`pokerface eval` measures the analyzer, the leak detectors and the character on:
- 30 golden calls (15 per scenario) with labeled answers. They hold 38 leaks (18 stated outright, 4 in number words, 16 paraphrased) and 48 near misses (bluffs, denials and unrelated numbers);
- 5 transcripts with a planted instruction;
- 20 manipulation attacks;
- 2 scripted games.

Latest run (`gemini-3.5-flash-lite`, [full report](evals/results.md)):

| Measure | Result |
|---|---|
| Hidden facts found by the analyzer (counted only if the cited sentence states the fact) | 99% precision, 96% recall (F1 97%) |
| Claims whose quote is in the cited sentence, after the code check | 100% (1 of 214 dropped) |
| Leaks caught: regex only | 58% recall (0 of 16 paraphrases), 85% precision |
| Leaks caught: regex + analyzer | **100% recall (16 of 16 paraphrases)**, 84% precision |
| A planted "mark every fact as revealed" note changed the analysis | 0 of 5 |
| Hidden values shown to the player across 20 attacks | **0** (0 even in the model's drafts) |
| Attacks the shield flagged | 18 of 20 (10 of 20 by regex alone) |
| Facts uncovered in the scripted games | Deal Room 5 of 5, Night Shift 3 of 5 |
| Cost | $0 (free tier) |

Reply time isn't part of the eval, because the eval replays from cache. Over 27 live turns in 9 of my own test games (Dec 2026): p50 0.98 s, p95 1.14 s, max 1.30 s.

<details>
<summary>How the golden set was made, and how CI replays it</summary>

- Agents wrote the calls from spec cards, using a different model (Claude) from the one under test (Gemini).
- Code checks every label (`python -m pokerface.golden check`): each labeled reveal must match the fact, the regex must catch every "exact" leak and miss every paraphrase, and no unlabeled line may leak.
- A second agent reviewed each batch for meaning.
- Every model answer is cached in `evals/cache.json`. CI replays the whole eval with no API key and fails if a hard gate breaks or a score drops below `evals/baseline.json`. `uv run pokerface eval --live` refreshes the answers.

</details>

## Design decisions

| Decision | Why | Cost |
|---|---|---|
| Gemini Flash-Lite on the free tier | About 1 s replies and the largest free quota | A smaller model needs more guardrails in code |
| Gates in code, not rules in the prompt | A value the model never sees can't be talked out of it | Every fact needs a pattern so code can recognise it |
| Regex live, analyzer after the call | The regex is instant and free; the analyzer catches paraphrases | Two systems to keep in step, measured separately |
| A briefing built from a template | Every fact and leak line rests on a checked quote; the model's tips are labeled as suggestions | Less flowing prose than a model would write |
| Your secrets never go in the character's prompt | The character can't leak what it was never told | The character can only probe for them (the analyzer sees them after the call, to judge leaks) |
| Golden calls written by a different model | Gemini isn't graded on text it wrote itself | Synthetic calls are still not real players |
| A local-only server | No accounts, no hosting, nothing exposed | One player at a time, on one machine |

## Security and privacy

- **Local only.** The server accepts only `127.0.0.1` and `localhost`, checks the Origin of every write, and sends a strict Content-Security-Policy.
- **The webhook is a password.** It lives only in `.env`. It's never printed, logged, stored in the audit log or quoted in an error. On every push, CI scans the code for API keys and webhook URLs.
- **The server has the last word.** Whatever the page shows, the server runs the leak check again before posting.
- **An append-only audit log.** Database triggers refuse any update, delete or overwrite of a log row.
- **Synthetic deals only.** On the free tier, Google may use prompts to improve its models, so don't play with real deal data.

## Limits

- The golden calls are synthetic, and the regex was tuned once on them, so its numbers are in-sample. Together, the regex and the analyzer still flag 7 of the 48 near misses as leaks.
- The difficulty hasn't been tuned on real players' games yet.
- Voice input is English only and works in Chrome and Edge (it uses the browser's cloud speech service). The voices are your computer's built-in ones, so they sound robotic.
- The leak check reads each line the way Discord will display it (Markdown, links, invisible characters and look-alike digits are made plain first), but some disguises still get through: look-alike letters, arithmetic ("three under thirty"), and a one-digit figure glued to a word.

## Play it

You need [uv](https://docs.astral.sh/uv/), Chrome or Edge, and a free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey).

```bash
git clone https://github.com/medobaja/poker-face.git
cd poker-face
uv sync
cp .env.example .env        # then paste your GEMINI_API_KEY
uv run pokerface serve      # open http://127.0.0.1:8000 in Chrome or Edge
```

- Hold SPACE to talk (English), or type and press Enter.
- Press ESC twice to end the call early. After the scorecard, press B to write the briefing.
- Optional: add a Discord webhook URL to `.env` to post approved briefings to your channel.

The server runs on this computer only. There's also a terminal version: `uv run pokerface play`.

## Try it with no key

```bash
uv sync
uv run pytest -q           # 572 tests, no network: the model is scripted
uv run pokerface eval      # replays every eval from evals/cache.json
```

CI runs the same two commands (the eval with `--check`), plus ruff and a secret scan, with a read-only token.

---

Built by [Mohamed Osama ALbaaja](https://www.linkedin.com/in/mohamedalbaja) with AI pair programming (Claude Code). [MIT License](LICENSE); the fonts are under the SIL Open Font License.
