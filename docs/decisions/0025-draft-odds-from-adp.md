# 0025. Draft odds use ADP alone, fit on the league's own drafts

- Status: Accepted
- Date: 2026-12-22

## Context
On draft day the question is whether a player will still be there at your next pick. ADP, each
member's open roster spots and their past habits could all help answer it.

## Decision
- Model each pick as a choice among the available players (conditional logit), fit on the league's earlier drafts. Simulate the picks before yours (`lasts.py`).
- `nflm draft-odds` uses ADP only. Roster spots and habits stay in `nflm lasts-backtest` as variants.
- Show nothing surer than "<5%" or ">95%".
- Keep ADP as it was on draft day in `data/adp/`, and use that copy from then on.

## Why
Features and settings were chosen on 2022-2024, then tested on 2025 and 2026. Brier score is the
squared miss of the chance, so lower is better.

| Model | Brier | Right calls |
|---|---|---|
| Count the picks in between | 0.286 | 71.4% |
| **ADP (live)** | 0.161 | 77.1% |
| ADP + roster spots | 0.160 | 76.9% |
| ADP + roster spots + habits | 0.159 | 77.1% |

- Roster spots change Brier by -0.0013 (95% interval -0.0062 to +0.0036). Habits change it by a further -0.0008 (-0.0031 to +0.0007). Neither is clear of zero.
- Roster spots do predict who takes which position. That mostly averages out over the picks before yours.

## Consequences
- Five drafts of one league is little evidence. Rerun `nflm lasts-backtest` after each draft. 2025 and 2026 have now been looked at, so 2027 is the next clean test.
- Chances between 50% and 75% came true 57% of the time against 65% predicted, so treat them as closer to a coin flip.
- ADP for 2022-2025 was published up to two weeks after those drafts, except 2023. 2026 uses the draft-day copy.
