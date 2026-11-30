# Poker Face

**A negotiation game against an AI character. Get the facts it's hiding out. Keep your client's secrets in.**

You advise the founders selling Lumen Freight, on a first call with Victoria Hale, a private-equity buyer. She's hiding five things: who signs off, her deadline, her deal-breaker, who else she's looking at, and her top price. You're hiding three: your client's floor price, that the other bidder walked away, and a bad quarter. You have three minutes.

> Work in progress. The engine and the terminal game are done. Next come the evidence-cited scorecard and evals, then the browser game with voice.

## How it works

- **Code decides what the character may say. The model only decides how.** Each hidden fact has a gate in the scenario file: how much trust Victoria needs first, and which facts must come out before it. A value goes into the prompt only once its gate opens, so no prompt trick can pull out a value the model was never given.
- **The game knows the truth.** A fact counts as uncovered only when code finds its value in the reply. The model's own report is just a cross-check.
- **Leaks are caught however you say them.** "$26M", "twenty-six million", "26 mil" and "we won't go below twenty-six" all count. Code reads number words as figures, and it skips "26 months" or "26 customers".
- **Prompt-injection defense.** Your lines are fenced off as data. A regex and the model both watch for manipulation, and trying it costs you trust.
- **No invented numbers.** If the character says a price that isn't on its card or said on the call, the reply is redone once. A reply that would give away a locked fact is never shown.
- **Built for a free tier and a shaky connection.** It uses a reply cache, waits as long as Gemini asks (with a cap), and switches to a fallback model. If all else fails, the character says "give me a second" instead of the game showing an error.
- **Every game becomes a transcript** in the Fireflies format, ready for analysis.

## Play in the terminal

You need [uv](https://docs.astral.sh/uv/) and a free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey).

```bash
git clone https://github.com/medobaja/poker-face.git
cd poker-face
uv sync
cp .env.example .env        # then paste your GEMINI_API_KEY
uv run pokerface play       # add --minutes 5 if you type slowly
```

The API for the browser game is `uv run pokerface serve`. It runs on this computer only.

## Tests

`uv run pytest`. The tests need no network and no API key, because the model is scripted.

---

Built by [Mohamed Osama ALbaaja](https://www.linkedin.com/in/mohamedalbaja) with AI pair programming (Claude Code).
