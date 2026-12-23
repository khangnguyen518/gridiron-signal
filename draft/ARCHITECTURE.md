# Architecture Reference

Deeper technical reference for this project. See [README.md](README.md) for
setup/run commands. This doc explains *what each piece is for* and *why*
specific constants/decisions were made -- most of that reasoning also lives
as comments in the actual files; this pulls it into one place.

## Data flow

```
Sleeper API ─┬─> ingestion/*.py ─┐
ESPN API     ─┤                  │
FFC API      ─┤                  ▼
Community    ─┘         BigQuery ff_raw (raw tables, 1:1 with API payloads)
sheet (manual)                   │
maddenratings.com                │  dbt staging/  (cast/clean views)
(in progress) ───────────────────┤  dbt intermediate/  (business logic: scoring join,
                                  │                      name-matching, trailing windows)
                                  ▼  dbt marts/  (materialized tables)
                         BigQuery ff_marts
                                  │
                                  ▼
                  dashboard_app/app.py (Dash, loads marts into pandas at
                                        startup, port 8051)

modeling/backtest_projection_model.py -- separate, offline-only, reads
ff_marts directly, does NOT feed the dashboard or any dbt model.
```

## Data sources

| Source | What it provides | Script | Auth | Matched onto `player_id` via |
|---|---|---|---|---|
| Sleeper API (`api.sleeper.app`) | Players, league scoring settings/rosters, weekly actual stats + projections (incl. `adp_dd_ppr`), per-week team/opponent | `fetch_players.py`, `fetch_league.py`, `backfill_stats.py`, `backfill_projections.py`, `update_current_week.py` | None (undocumented public API) | Native -- this IS the player_id space |
| FantasyFootballCalculator (`fantasyfootballcalculator.com/api/v1/adp`) | Independent ADP pool | `fetch_adp_ffc.py` | None | Team+position for DEF; normalized name (`int_ffc_adp_matched.sql`) for everyone else |
| ESPN fantasy read API (`lm-api-reads.fantasy.espn.com`) | 3rd independent ADP pool, `percent_owned`, ESPN's own `injuryStatus` | `fetch_adp_espn.py` | None (unofficial) | Normalized name only (`int_espn_adp_matched.sql`) -- no team field in this payload |
| ESPN scoreboard API (`site.api.espn.com`) | NFL schedule (bye weeks, opponents) | `fetch_schedule.py` | None | Team abbreviation (`WSH`→`WAS` is the one mismatch vs. Sleeper's convention) |
| JuiceBoxOne community Google Sheet | Yahoo/FantasyPros/ESPN/Sleeper-community expert ranks | `load_community_rankings.py` | Manual `.xlsx` download (no unauthenticated Sheets API access) | Normalized name (`int_community_rankings_matched.sql`) |
| `theedgepredictor/nfl-madden-data` (GitHub) | Team O-line Pass Block/Run Block ratings (estimated starters) | `fetch_madden_oline_ratings.py` | None (public GitHub Parquet file) | Team abbreviation only -- no per-player match needed, see below |

"Normalized name" matching = lowercase, strip non-alphanumerics
(`lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', ''))`), applied
identically on both sides of the join. It's best-effort -- a handful of
players can fail to match on spelling/suffix differences between sources.
ESPN's own player pool additionally has genuine name collisions (fixed with
a `qualify ... order by percent_owned desc` pick-the-real-one tiebreak in
`int_espn_adp_matched.sql`).

## dbt layer

**Staging** (`models/staging/`) -- one view per raw table, cast/clean only,
no logic. `sources.yml` lists every `ff_raw` table dbt reads from.

**Intermediate** (`models/intermediate/`) -- where the actual logic lives:

- `int_weekly_actual_points` / `int_weekly_projected_points` -- the core
  scoring engine. Joins long-format raw stats to `stg_league_scoring_settings`
  by `stat_name` and sums `stat_value * points_per_unit`. A stat with no
  matching scoring rule (snap counts, `gp`, etc.) simply drops out -- that's
  intentional, not a bug.
- `int_weekly_supplemental_stats` -- pivots volume/efficiency/snap-share
  stats wide for display (not scoring).
- `int_trailing_snap_share` -- trailing 4-game snap share, grain
  `player_id`. The 4-game window was picked by backtesting 1-8 game windows
  against real next-game snap share across 2018-2025 (lowest MAE/highest
  correlation at N=4).
- `int_points_allowed_by_matchup` / `fct_defense_vs_position` (mart) --
  points allowed per position per defense, season-to-date.
- `int_bye_weeks` -- anti-join a team against all 18 weeks of its own
  schedule; whichever week has no matching row is the bye.
- `int_injury_rate` -- games missed vs. team games played, last 3 seasons,
  using each player's real per-week team (not `dim_player`'s single
  snapshot, which would be wrong for anyone ever traded).
- `int_ffc_adp_matched`, `int_espn_adp_matched`, `int_community_rankings_matched`
  -- the three name-matching reconciliation models described above.

**Marts** (`models/marts/`):

- `dim_player` -- one row per `player_id`.
- `fct_player_week` -- grain `(player_id, season, week, league_id)`: actual
  vs. projected points, volume/efficiency context stats. This is the
  per-game truth everything else builds on.
- `fct_player_season` -- grain `(player_id, season, league_id)`: totals,
  points-per-game, positional rank, week-to-week `points_stddev`.
  `total_projected_points` is restricted to weeks the player actually
  played (`actual_points is not null`) -- see "Bugs found and fixed" below.
- `fct_defense_vs_position` -- grain `(defense_team, season, position)`:
  season-to-date matchup difficulty, `difficulty_rank` 1 = toughest.
- `fct_draft_board` -- grain `(player_id, league_id)`, one row per player
  for the current season. The big one -- see below.

### `fct_draft_board` column reference

Grouped by what they're derived from (full descriptions with the reasoning
behind each also live in `models/marts/schema.yml`):

**Identity/status**: `full_name`, `position`, `team`, `injury_status`,
`injury_body_part`, `injury_notes` (Sleeper's live snapshot),
`depth_chart_position`, `depth_chart_order`.

**Durability**: `recent_team_games`, `recent_games_missed`, `injury_rate`
-- games missed / team games over the last 3 completed seasons, counting a
game as missed when the player has no actual points for it. Each season uses the
team he appeared with most, and a season he has no rows for is left out of both
sides. Caveat: this can't distinguish a
real injury from a healthy scratch or a backup who never earned snaps --
weight it more for an established starter.

**Role**: `trailing_snap_share_avg`, `trailing_games_used` -- trailing
4-game window (see above), independent of season boundary.

**Schedule**: `bye_week`, `next_opponent`, `next_opponent_week` (advances
week-to-week as the season is played), `season_sos_avg_points_allowed`,
`season_sos_rank`, `season_sos_opponents_matched` -- full-season strength
of schedule, averaged across all 17 real opponents, using a **3-season**
trailing window per opponent's defense-vs-position (backtested 1-4 season
windows: unlike snap share, defense quality persists more year-to-year, so
accuracy improved monotonically with more history: 1yr MAE 2.66 → 3yr MAE
2.26, with diminishing returns past 3 seasons). The rank is among all players at
the position (1 = hardest), so teammates tie and it runs far past 32.

**Projection**: `projected_points` (final, with fallback applied),
`projected_points_per_game`, `projected_points_season_total`,
`weeks_projected` -- averaged across all projected weeks, not just week 1
(a season outlook, not one game's signal).

**Prior season reference**: `last_season_games_played`,
`last_season_total_points`, `last_season_points_per_game`,
`last_season_points_stddev`, `last_season_projected_points_per_game`,
`last_season_avg_pts_vs_projected`. The **4-game minimum gate**
(`last_season_games_played >= 4`) before trusting `last_season_points_per_game`
as a `projected_points` fallback exists because of a real bug: Jameis
Winston's 2-game 2025 sample (12.04 + 33.24 points) averaged to 22.64 and
ranked #1 QB overall despite having zero real 2026 projection.

**ADP (3 live-API sources)**: `adp_sleeper`, `adp_ffc`, `ffc_times_drafted`,
`adp_espn`, `espn_percent_owned`, `injury_status_espn`, then blended into
`adp_min`/`adp_max`/`adp_median`/`avg_adp`. `adp_sleeper` is a **median
across all real (non-sentinel) weeks**, not one week's value -- Sleeper's
own `adp_dd_ppr` was confirmed to vary 255-330 across weeks for the same
player (per-week cache shards, not one canonical live number), so any
single week bakes in whatever staleness/glitch that shard had.

**Expert ranks (community sheet, 4 sources)**: `rank_yahoo`,
`rank_fantasypros`, `rank_espn`, `rank_sleeper_community`, blended into
`avg_rank`. Kept separate from the ADP group -- these are a
manually-refreshed sheet snapshot, not live API pulls.
`rank_sleeper_community` genuinely disagrees with `adp_sleeper` for
certain committee RBs (confirmed as real data, not a pipeline bug) --
likely platform-specific user behavior on Sleeper's own draft rooms vs.
expert consensus.

**Landmine score**: `landmine_score = avg_rank - adp_median` -- a
transparent, re-derivable replacement for the community sheet's own opaque
0-10 landmine score. Positive = market drafting earlier than experts
rank them (a "reach"); negative = a value pick.

**Tiering**: `position_rank`, `position_tier` -- gap-based, not fixed-size
tiers. A relative gap (this player's drop as % of the player ranked just
above) is compared against `tier_gap_relative_threshold` (0.03 in
`dbt_project.yml`, tuned against real 2026 preseason projections restricted
to each position's top 40). A *relative* gap was necessary because these
projections decline smoothly with no dramatic cliffs -- an absolute-points
threshold either never tripped or was dominated by the long flat tail.

The Tiers tab's **Flex** choice ranks RB, WR and TE together by projected points
and tiers them with the same rule. The dashboard computes it (`ui.flex_tiers`),
so it is not a mart column. Its threshold is 0.015: three positions in one list
sit closer together, and at 0.03 the 2026 board put everyone after the top
eight in one tier. Like 0.03, it was set by looking at one season's board, not
tested against results.

## Dashboard (`dashboard_app/app.py`)

Single-file Dash app, loads all 4 marts into pandas at import time (no
per-request BigQuery calls). The marts hold a player's current team for every
season, so it also reads each season's real team, or teams after a trade, from
`stg_weekly_matchups` for the season stats and the player card. `ui.py` holds the controls, tables, tiers and chart
styling and reads no data, so `tests/test_draft_ui.py` covers it without BigQuery.
Column explanations live once, in `ui.HELP`: they show when hovering a column
name and in the Board's "What the columns mean" list. Add an entry there for any
new column. Colors are CSS variables in `assets/board.css`, shared with the simulator and
scouting pages, and follow the system's light or dark setting. Plotly cannot
read CSS variables, so the stylesheet also recolors chart text and grid lines.

**Tabs**: Board (cheat sheet; Player stays pinned, and the Columns buttons
switch between Value, Role, Risk and schedule, last season, or everything),
Tiers (players grouped by tier, by position or for the flex spot, click one to open the Player tab), Player
(headline numbers, points by week, season trend), Compare (two to four players
side by side: draft outlook, one season's stats, points by week and by season;
the best number in a row is marked only where a best makes sense), Season stats (sortable
table and projected-vs-actual scatter), Live draft (your turn, players left,
latest picks, players left in each tier).

**Player card**: hovering a name on Board, Tiers, Season stats or Live draft shows
the season's key numbers, points by week and points a game by season.
`assets/hover.js` fetches it from the app's `/player-card` route and `ui.player_card`
draws it. It shows the last season the player played, or the chosen season on
Season stats, and always counts every week. The left and right arrow keys step
through the seasons he played. Each season shows the team he played for then. Touch screens have no hover, so
tapping a name opens the Player tab as before.

**"Ignore Last Game" toggle** -- a real design wrinkle: `fct_draft_board`'s
`last_season_*`/`projected_points_*`/`trailing_snap_share_*` columns are
static dbt-materialized values that always include every week. Since a UI
toggle can't trigger a dbt rebuild, `apply_ignore_last_game()` recomputes
those specific columns live in pandas (mirroring the dbt logic) whenever
the toggle is on, so the whole app behaves consistently without needing a
rebuild. `SEASON_MAX_WEEK` (season → last real played week, 17 pre-2021,
18 from 2021 on) drives what counts as "the last game."

**Click-to-drill-down** -- reads `derived_virtual_data` (the currently
*displayed*, sorted/filtered row order), not `data` (which stays in
original order) -- using `data` was a real bug where a sorted table's
click resolved to the wrong player. `_navigate_to_player()` centralizes
season resolution: prefers the season the click came from, else the
player's most recent season with real played games (not just "any data,"
which would almost always land on the current, winless season).

## Modeling (`modeling/backtest_projection_model.py`)

Separate, offline-only, no dashboard/dbt wiring by design -- this answers
"is a custom projection model even worth building," not a production
feature.

**Methodology**: walk-forward validation -- for each test season
2020-2025, train a per-position `Ridge(alpha=1.0)` on strictly earlier
seasons, predict the test season, compare MAE/correlation against (a)
Sleeper's own projection and (b) a naive trailing-points average. An
ensemble blend weight (model vs. Sleeper) is tuned only on the training
set, to avoid leaking test-season info into the weight choice.

**Round 1** (3 features: trailing points, trailing snap share, opponent
SOS): model alone lost to Sleeper (MAE 5.664 vs. 5.450); a tuned blend
essentially tied Sleeper (5.447 vs. 5.450, avg blend weight 0.33 on the
model). TE showed the blend winning consistently; WR mostly favored
Sleeper alone; QB/RB were a coin flip.

**Round 2** (+4 features: trailing red-zone opportunities, trailing target
share, trailing air yards, age): **no improvement** (model MAE 5.667,
blend MAE 5.450 -- exactly tied with round 1). Interpreted as these being
correlated with/redundant against the existing trailing-points feature
rather than genuinely new information.

**Conclusion (closed investigation, per explicit call)**: not worth
productionizing as-is. The one remaining untested, genuinely different
lead is Vegas-derived implied team totals (forward-looking, market-derived
signal) -- see the in-progress Madden O-line ratings note below for a
similar "is this actually new information or just another usage proxy"
question applied to a different data source.

## Madden O-line ratings (`oline_avg_pass_block`, `oline_avg_run_block`)

`ingestion/fetch_madden_oline_ratings.py` pulls team O-line quality from
`theedgepredictor/nfl-madden-data`, a maintained GitHub dataset of Madden
player ratings, one Parquet file per season back to 2001
(`data/madden/dataset/{season}.parquet`, `raw.githubusercontent.com`).

**This replaced an earlier maddenratings.com scraper.** That approach was
verified working (confirmed real Pass Block/Run Block data via direct
requests), but maddenratings.com's Cloudflare protection later started
returning a hard 403 on every non-homepage request -- confirmed a week
apart, not a transient rate limit. Rather than work around a small site's
anti-bot protection, the GitHub dataset turned out to have the same
underlying data in a cleaner, more reliable form, with a bonus: it's
usable for backtesting too (see below), which the maddenratings.com
sub-attribute data never was.

**Pipeline**: `stg_madden_oline_ratings.sql` (cast/clean) →
`int_madden_oline_team_ratings.sql` (grain `team`: the 5 highest
Overall-Rating O-line players per team, treated as starters since the
dataset only has a generic `"OL"` position with no LT/LG/C/RG/RT slot or
starter/backup flag -- backups are reliably lower-rated in Madden, so this
is a reasonable proxy -- averaged into `oline_avg_pass_block`/
`oline_avg_run_block`) → joined into `fct_draft_board.sql` on
`player.team = oline_ratings.team`. Shown for every player regardless of
position (not just QB/WR for pass block, RB for run block), per explicit
instruction -- useful context either way. ~49 of 624 draft-board rows are
null here, all players with no current team on file (free agents) -- an
unavoidable gap for a team-level join, not a bug (verified directly).

**Season lag, and the Aug 21 refresh**: this GitHub repo's own update
workflow only runs a few times a year (Aug/Sept, cron
`0 6 */2 8,9 *` = every odd day at 6am UTC), timed around each year's new
Madden edition. As of this write-up, season 2026 (Madden 27) hasn't been
published there yet -- `int_madden_oline_team_ratings.sql` picks whatever
the **max available season** is (currently 2025) rather than assuming it
matches `current_season`, and `oline_ratings_season` is exposed as its own
column specifically so this is never silently stale. A **local cron job**
(`crontab -l`, not a cloud routine -- the
BigQuery service-account keyfile the ingestion needs is local-only
credentials that shouldn't be copied into a cloud sandbox) is scheduled
for **9:00am on August 21** (the day before this league's draft) to re-run
`ingestion/run_madden_fetch_cron.sh`, which just re-invokes
`fetch_madden_oline_ratings.py` -- if Madden 27 has been published to the
source by then, this picks it up automatically with no code changes;
output logs to `logs/madden_fetch.log`. Remember to `dbt build` afterward
to actually refresh `fct_draft_board`, and to remove the cron entry after
this year's draft (cron's day/month fields recur yearly).

## Bugs found and fixed (for future reference)

- **Phantom-week bug**: `total_projected_points` originally summed every
  week Sleeper returned a projection for, including weeks a player never
  actually suited up (inactive/practice squad -- 1,000+ such rows per
  season system-wide). Fixed by restricting to weeks with
  `actual_points is not null`, in both `fct_player_season.sql` and the
  dashboard's `compute_season_stats()`.
- **ESPN name collisions**: two "Justin Jefferson" entries in ESPN's own
  player pool fanned out a join and broke `fct_draft_board`'s grain
  uniqueness test. Fixed with a `qualify row_number() ... order by
  percent_owned desc = 1` tiebreak.
- **Small-sample fallback bug**: Jameis Winston's 2-game 2025 sample
  ranked #1 QB overall via an unguarded `last_season_points_per_game`
  fallback. Fixed with a `games_played >= 4` gate.
- **`adp_dd_ppr` instability**: Sleeper's own ADP field varies week to
  week for the same player (per-week cache shards). Fixed by taking the
  median across all real (non-sentinel) weeks instead of one week's value.
- **Dash 4.x dropdown theming**: earlier dark-mode CSS targeted obsolete
  react-select `.Select-*` classes; Dash 4 rewrote the component with
  `dash-dropdown-*` classes. Found by grepping the installed
  `dash/dcc/async-dropdown.js` bundle for the real class names.
- **Click-to-drilldown row mismatch**: `active_cell["row"]` indexes into
  the *displayed* (sorted/filtered) order; reading from `data` (original
  order) instead of `derived_virtual_data` resolved clicks to the wrong
  player after sorting.
- **`schema.yml`'s custom `accepted_range` test syntax didn't match its
  own macro**: 5 usages wrapped `min_value`/`max_value` in a nested
  `arguments:` key, but `macros/test_accepted_range.sql`'s signature only
  ever took flat kwargs -- this happened to work under whatever dbt-core
  version was originally used, but broke (`macro ... takes no keyword
  argument 'arguments'`) once a fresh venv resolved a different dbt-core
  release. Fixed by flattening to match the macro's actual signature.
- **`dbt-core` 1.7.9 + `protobuf` 7.x**: a fresh install of this project's
  unpinned `requirements.txt` pulls the latest `protobuf`, which removed a
  kwarg (`including_default_value_fields`) dbt-core 1.7's own exit-time
  telemetry logging still calls -- `dbt build`/`dbt run` complete and
  report real results (`PASS=44 WARN=0 ERROR=0`, etc.) but then throw and
  exit 1 anyway. Cosmetic, not a real failure -- confirmed the actual
  build/test output is correct before this fires. Downgrading protobuf
  isn't viable (breaks `google-cloud-bigquery`'s own newer requirement);
  upgrading `dbt-bigquery` past 1.7.9 hit an unrelated SSL/cert error
  fetching a 1.8-specific build asset. Left as a known quirk -- verify dbt
  runs by reading output/querying data, not by trusting the exit code.
