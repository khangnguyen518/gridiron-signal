# Draft scouting report

`nflm scout` shows how each member of a Sleeper league drafts, from every completed draft in the
league's history.

```bash
uv run nflm scout                          # league and user from .env
uv run nflm scout --user "display name"    # mark your own card
```

It needs no BigQuery access. It writes to `output/scout/` (gitignored, since it holds member names):
`scout.html` (the page), `picks.csv` (every pick with its ADP) and `habits.csv` (every estimate).

## How a habit is measured
- **Drafts:** Sleeper's `previous_league_id` chain. Only current members get a card, but past members count toward the league average.
- **ADP:** FantasyFootballCalculator PPR for that season, matched on name and position. Its past seasons come from 12-team drafts.
- **Players passed over:** at each pick, how many QBs, RBs, WRs and TEs with a better ADP were still available, capped at 40. Counting available players instead of `pick - ADP` handles keepers, including those Sleeper does not list (see [draft-odds.md](draft-odds.md)). Rounds 1-10 only, without keepers.
- **Gap to the league:** the member's value minus the league average of the same draft, so a league-wide change is nobody's habit.
- **Shrinkage:** gaps are pulled toward zero by how much members really differ on the habit compared with their own year-to-year swings (empirical Bayes). One draft moves an estimate very little.
- **Listed on a card:** 3 or more drafts and at least 0.9 model probability that the direction is right.

## Does it predict?
For each draft from the league's third on, the report predicts every member's gap from earlier drafts
only, and compares the miss with assuming the league average. The page's last table row shows the result.
A habit that did not help is marked as a weaker sign.

Few drafts and members go into this test, so read it as a sanity check. Use habits as a nudge on top of
ADP and open roster spots. "Possible favorites" (players and NFL teams) are plain counts, not tested.
