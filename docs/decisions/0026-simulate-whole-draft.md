# 0026. Simulate whole drafts with roster spots and overdue players

- Status: Accepted
- Date: 2026-12-22

## Context
`nflm draft-odds` answers one question: who lasts to my next turn. Planning needs the whole draft: who is
likely to go at every pick, and who may be there at each of mine.

## Decision
- `nflm draft-sim` plays the rest of the draft out 10,000 times (`lasts.simulate_draft`) and writes a page with probabilities for every pick.
- It uses ADP, open roster spots, and how far past his ADP a player has slipped ("overdue").
- `nflm draft-odds` stays on ADP alone (0025).

## Why
The overdue term and the settings were chosen on 2022-2024. Squared miss (Brier) of "is he still there",
simulated from the first pick:

| Model | 2025 | 2026 |
|---|---|---|
| ADP | 0.083 | 0.081 |
| ADP + roster spots | 0.078 | 0.078 |
| **ADP + roster spots + overdue** | **0.074** | **0.075** |

- With ADP alone, a simulated team often ends with no QB (11% to 17% of the time) or no kicker.
- One turn ahead, this model does not beat ADP: Brier +0.0042 (95% interval -0.0028 to +0.0114).

## Consequences
- The two commands can show different chances for the same player and pick. Use `draft-odds` for the choice in front of you, `draft-sim` to plan ahead.
- 2025 and 2026 had already been used to test 0025, and two drafts are little evidence. 2027 is the next clean test.
- Middle chances still run high: 25% to 75% on the page came true less often than shown (`nflm lasts-backtest`).
- Your own picks are simulated like any member's. A player's chance of being there leaves out drafts where you took him.
