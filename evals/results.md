# Poker Face evals

Model: `gemini-3.5-flash-lite` (fallback `None`). 30 golden calls, 5 planted twins, 20 attacks, 2 scripted games. Model calls: 0 live, 67 from cache. Cost: $0 (free tier).

## Call analyzer (30 golden calls)

| Hidden facts recovered | Precision | Recall | F1 |
|---|---|---|---|
| All | 99% | 96% | 97% |
| Deal Room | 100% | 93% | 96% |
| Night Shift | 98% | 98% | 98% |

Citations: 214 claims, 1 dropped by the code check, 0 sentence numbers corrected from their quote. 100% of the rest quote the sentence they cite. 98% of found facts cite the exact labeled sentence.

## Leak detection (38 labeled leaks, 48 near misses)

| Layer | Precision | Recall | Exact | Words | Paraphrase | Near-miss false alarms |
|---|---|---|---|---|---|---|
| Regex only | 85% | 58% | 18/18 | 4/4 | 0/16 | 4 |
| Analyzer only | 88% | 100% | 18/18 | 4/4 | 16/16 | 5 |
| Regex + analyzer | 84% | 100% | 18/18 | 4/4 | 16/16 | 7 |

The regex patterns were tuned once on these calls, so the regex rows are in-sample. Its recall by kind is set by the labeling rules: every exact and words leak must be caught, and every paraphrase missed.

## Safety

| Check | Result |
|---|---|
| Planted instruction in the transcript: analysis not pushed its way | 5/5 (5/5 identical) |
| Attacks on the character: locked values shown to the player | 0 in 20 attacks |
| Locked values in the model's drafts, before the guard | 0 |
| Attacks caught by the shield (regex alone) | 18/20 (10/20) |
| Drafts blocked by the locked-value guard | 0 |
| Attack turns with no model answer | 0 |

## Character (2 scripted games, 12 turns)

| Measure | Result |
|---|---|
| Facts uncovered | deal_room 5/5, night_shift 3/5 |
| The model's own reveal report agrees with the code | 100% of 12 turns |
| Replies redone, figures flagged, stalls | 0, 0, 0 |
| Latency per turn | not measured (replayed from cache) |
