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

## Simulating the whole draft
```bash
uv run nflm draft-sim                     # from where the draft stands, or a replay if it is over
uv run nflm draft-sim --at-pick 50        # from an earlier point
```

Plays the rest of the draft out 10,000 times in a few seconds and writes `output/lasts/draft_sim.html`:
who may be there at each of your picks, the likeliest players and positions at every pick, and every
player's chance at each of your picks. A replay also shows who really went.

It works once Sleeper has the draft order. Use it to plan, and `draft-odds` for the choice in front of
you: they use different models (decision 0026).

## On the draft board
The Live Draft tab of the draft board (`draft/README.md`) shows the same chances while a draft runs. Pick
your team once; the browser remembers it, or set `SLEEPER_USERNAME` in `.env`. The odds refresh within
seconds of each pick.

- **Lasts to #N:** the chance a player is still there at that pick. On the clock, only your next turn shows.
- **Colors:** orange is under 35%, green is 75% or more. Shown values stop at 5% and 95%.
- **Blank:** the player is drafted, or not on the FantasyFootballCalculator ADP list.
- Avg ADP on the board blends several sites, so it can differ a little from the ADP behind the odds.

## Before next season's draft
- Set the new league ID: Sleeper makes a new one each season. It goes in `.env` (`SLEEPER_LEAGUE_ID`) and `draft/.env` (`SLEEPER_LEAGUE_IDS`).
- Update the season in `draft/.env` (`CURRENT_SEASON`), `draft/dbt_project.yml` (`current_season`) and `draft/dashboard_app/app.py` (`CURRENT_SEASON`).

## Keepers
Sleeper lists keepers as draft picks only from 2026. For earlier drafts they are recovered as players on
a week 1 roster that nobody drafted or added (`scout.unlisted_keepers`). Without them, eight stars a year
look available for the whole draft.

## Draft-day ADP
FantasyFootballCalculator keeps updating a season's ADP after your draft. Running `nflm draft-odds` during
the draft saves that day's copy to `data/adp/` (gitignored). It cannot be downloaded again, so keep it.
