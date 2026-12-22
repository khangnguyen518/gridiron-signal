# Draft odds

`nflm draft-odds` shows the chance each available player is still there at your next two turns.

```bash
uv run nflm draft-odds                    # league and user from .env, the draft as it stands now
uv run nflm draft-odds --user "display name" --at-pick 21   # replay a draft from pick 21
uv run nflm lasts-backtest                # test the odds on the league's past drafts, about 30 seconds
```

Run it again after each pick. It takes a few seconds, reads only public APIs, and saves every player to
`output/lasts/draft_odds.csv`.

- **Columns:** the first chance is for your next pick. The second is for your next turn after that, assuming you take someone else. Two picks in a row count as one turn. On the clock, the first column is >95% for everyone, so read the second: it is the cost of waiting.
- **Order:** snake drafts, with traded picks, keepers and third-round reversal handled.
- **Model:** decision 0025. The players come from FantasyFootballCalculator's PPR ADP list.

## Keepers
Sleeper lists keepers as draft picks only from 2026. For earlier drafts they are recovered as players on
a week 1 roster that nobody drafted or added (`scout.unlisted_keepers`). Without them, eight stars a year
look available for the whole draft.

## Draft-day ADP
FantasyFootballCalculator keeps updating a season's ADP after your draft. Running `nflm draft-odds` during
the draft saves that day's copy to `data/adp/` (gitignored). It cannot be downloaded again, so keep it.
