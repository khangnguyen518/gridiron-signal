# Fantasy Football Draft Helper

Lives in gridiron-signal's `draft/` folder since decision 0024. Run every command here from `draft/`.

Sleeper league scoring settings applied to real NFL stats/projections
(2018-2026), modeled in BigQuery/dbt, browsed in a Plotly Dash app.

For a deeper technical walkthrough (every data source, every dbt model,
the reasoning behind each tuned constant, and the modeling backtest
findings), see [ARCHITECTURE.md](ARCHITECTURE.md).

## What it does

- Pulls your Sleeper league's actual scoring rules (`scoring_settings`) and
  applies them to raw play-by-play-derived stat categories, instead of using
  Sleeper's generic PPR/half-PPR presets -- so points shown here match what
  your league actually scores.
- Backfills 2018-2025 actual weekly stats and 2018-2026 weekly projections
  (Sleeper's projection point values are only real starting 2018).
- Blends 3 independent live ADP sources (Sleeper, FantasyFootballCalculator,
  ESPN) plus a manually-refreshed community rankings sheet (Yahoo,
  FantasyPros, ESPN, Sleeper-community), with a transparent, re-derivable
  landmine score (avg expert rank vs. avg ADP).
- Real schedule/bye weeks + season-long strength of schedule, injury
  status/rate, trailing snap share -- all backed by empirically-chosen
  trailing windows, not assumed conventions.
- Team O-line Pass Block / Run Block ratings (estimated starters, from
  Madden ratings data) for every player on the Draft Board.
- dbt marts: per-game (`fct_player_week`), per-season (`fct_player_season`),
  defense-vs-position matchup difficulty (`fct_defense_vs_position`), and a
  draft board with gap-based auto-tiering (`fct_draft_board`).
- Dash app with 6 tabs: Board, Tiers, Player, Compare, Season stats, Live draft. Hover a
  player's name for a quick card, and press the left or right arrow to change its
  season. Follows your system's light or dark setting.
- An offline, non-production modeling script (`modeling/`) that backtests
  whether a regression model can beat Sleeper's own projections -- see
  ARCHITECTURE.md for the (currently negative) results.

## Setup

```bash
# from the gridiron-signal repo root
uv sync --group draft
source .venv/bin/activate
cd draft
set -a; source .env; set +a
```

`.env` holds `GOOGLE_CLOUD_PROJECT`/`GOOGLE_APPLICATION_CREDENTIALS` (same
service account as the `portfolio` repo, new BigQuery datasets), your
`SLEEPER_LEAGUE_IDS`, and the backfill season range.

The dbt profile `ff_dbt` lives in `~/.dbt/profiles.yml` (dataset `ff_marts`),
alongside `portfolio_dbt` -- same keyfile, different dataset.

## One-time historical load

```bash
cd ingestion
python fetch_players.py         # player dimension (~4.2k fantasy-relevant players)
python fetch_league.py          # your league's scoring settings + rosters
python backfill_stats.py        # actual stats, 2018-2025
python backfill_projections.py  # projections, 2018-2026
python fetch_schedule.py        # current-season schedule + bye weeks
python fetch_madden_oline_ratings.py  # team O-line pass/run block ratings
```

## Refreshing reference data (run whenever you want current numbers)

```bash
cd ingestion
python fetch_adp_ffc.py               # FantasyFootballCalculator ADP
python fetch_adp_espn.py              # ESPN ADP + injury status
python load_community_rankings.py     # community sheet -- see below for the manual step first
```

`load_community_rankings.py` reads from
`ingestion/manual_data/community_rankings.xlsx` (gitignored). There's no
unauthenticated way to pull a specific Google Sheet, so refreshing this one
is a manual step: open your copy of JuiceBoxOne's "ALL PPR Drafts" sheet,
File > Download > Microsoft Excel (.xlsx), save over that path, then run
the script.

## Weekly refresh during the season

```bash
cd ingestion && python update_current_week.py   # re-fetches CURRENT_SEASON only
cd .. && dbt build --project-dir . --profiles-dir ~/.dbt
```

## Rebuilding dbt

```bash
dbt build --project-dir . --profiles-dir ~/.dbt   # build + test
dbt run --project-dir . --profiles-dir ~/.dbt     # build only
dbt test --project-dir . --profiles-dir ~/.dbt    # test only
```

## Running the dashboard

```bash
uv run --group draft python dashboard_app/app.py
```

Runs on **port 8051** (not 8050 -- avoids clashing with any `portfolio`
generated dashboard app you might have running). Open
http://127.0.0.1:8051/.

During a draft, the Live draft tab also shows the chance each player lasts to
your next two turns. See [docs/draft-odds.md](../docs/draft-odds.md), which
also lists what to update before a new season's draft.

## Known limitations (v1)

- Fantasy points across all backfilled seasons use your league's *current*
  scoring_settings uniformly. If your league's scoring changed at some point
  since 2018, older seasons' points here won't reflect the rules in effect
  at the time. Your league's `previous_league_id` chain
  could be walked to pull season-specific settings if this matters later.
- `fct_draft_board`'s tiering (`tier_gap_relative_threshold` in
  `dbt_project.yml`, default 0.03) is tuned against 2026's actual preseason
  projection data restricted to each position's top 40. Raise for
  fewer/bigger tiers, lower for more/finer.
- Assumes a single configured league; multiple leagues with different
  scoring would need the `last_season` join in `fct_draft_board.sql`
  disambiguated further (see the comment there).
- `oline_avg_pass_block`/`oline_avg_run_block` reflect whichever Madden
  season is newest in the source dataset (`oline_ratings_season` column
  shows which), which can lag the actual current season by several
  months -- as of this writing that's season 2025, not yet Madden 27's
  2026 ratings. A local cron job re-fetches this on **August 21** (day
  before this league's draft) in case Madden 27 has been published by
  then; re-run `dbt build` afterward to pick it up. See ARCHITECTURE.md.
- `dbt build`/`dbt run` complete and pass all tests but exit with code 1
  due to a cosmetic `dbt-core`/`protobuf` version mismatch in this venv --
  verify success by reading the printed summary (`PASS=N ERROR=0`), not
  the exit code. See ARCHITECTURE.md's "Bugs found and fixed."
