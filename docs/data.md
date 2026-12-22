# Data

Every table this repo builds, what it reads, and the data facts that are easy to get wrong.

## Sources read

| Source | Object | Used for |
|---|---|---|
| sports_db staging | `stg_nflverse__schedules` | games, kickoff, closing spread and total, `lines_known_at` |
| sports_db staging | `stg_nflverse__player_stats_week` | player box scores (regular season, QB/RB/WR/TE) |
| sports_db staging | `stg_nflverse__team_stats_week` | team pass attempts, sacks, carries, pass and rush TDs |
| sports_db staging | `stg_nflverse__pbp` | red-zone targets, carries and trips (inside the 20, no two-point tries), play-calling rates |
| sports_db staging | `stg_nflverse__rosters_weekly` | weekly roster status (ACT, INA game-day inactive, RES, PUP, SUS) |
| sports_db staging | `stg_nflverse__injuries_history` | injury report and last practice status as known before kickoff |
| sports_db staging | `stg_nflverse__depth_charts_weekly` | weekly depth charts through 2024 (`int_player_game_depth`) |
| sports_db staging | `stg_nflverse__depth_charts_history` | daily depth chart snapshots, the format nflverse uses from 2025 (`int_player_game_depth`) |
| sports_db raw | `raw_nfl.rosters_weekly` | `sleeper_id` to `gsis_id`, which staging drops |
| this repo, `nflm_raw` | `kalshi_markets`, `kalshi_game_lines`, `kalshi_player_props` | hourly Kalshi snapshots recorded by `nflm record-lines` |
| this repo, `nflm_raw` | `projection_snapshots` | this week's live projections, daily and after Sunday inactives, from `nflm log-projections` (decision 0019) |
| draft helper | `int_weekly_projected_points` | Sleeper's projection, scored with the league's settings |
| draft helper | `int_weekly_actual_points` | Sleeper's league-scored actuals |
| FantasyFootballCalculator API | PPR ADP by season | `nflm scout` and `nflm draft-odds`, cached in `data/cache/`. Draft-day copies in `data/adp/` |

sports_db is nflverse data under CC BY 4.0. This repo is personal use. If any output is
ever shared, credit "Data: nflverse (CC BY 4.0)".

## dbt models (dataset `nflm_dev`)

### `int_team_games`
One row per team per regular-season game, 2010 onward, including future games (null stats).

| Column | Meaning |
|---|---|
| `game_id`, `season`, `week`, `kickoff_utc`, `team`, `opponent`, `is_home` | game keys |
| `spread` | expected margin from this team's side; positive means favored. nflverse `spread_line` is the home margin, so away rows flip it. |
| `total_line` | closing total |
| `implied_points` | `(total_line + spread) / 2` |
| `lines_known_at` | when sports_db first stored these line values |
| `points_scored` | final points, null before the game |
| `head_coach` | the team's head coach for the game, from the schedule |
| `pass_attempts`, `sacks`, `rush_attempts`, `pass_tds`, `rush_tds` | team volume from `team_stats_week` |
| `rz_pass_attempts`, `rz_rush_attempts` | red-zone plays from play-by-play |

Tests: unique `(game_id, team)`; `lines_known_at` before kickoff (warns, see below).

### `int_player_games`
One row per QB, RB, WR or TE per regular-season game played, 2010 onward.
Box score columns (`pass_attempts` ... `fumbles_lost`) are nullable source values coalesced to 0.
`fumbles_lost` sums rushing, receiving and sack fumbles lost. `rz_targets` and `rz_carries`
come from play-by-play. Tests: unique `(game_id, gsis_id)`, `gsis_id` not null.

### `int_player_xwalk`
Sleeper `player_id` to nflverse `gsis_id`, from every weekly roster row with both IDs.
One-to-one: a Sleeper ID with two gsis IDs, or a gsis ID with two Sleeper IDs, is dropped.
Tests: both columns unique and not null. See decision 0004. Kickers included since decision 0021
(105 pairs); no skill-player pair changed.

### `int_defense_games` and `int_kicker_games` (decision 0021)
One row per team defense per game played, and one per kicker per game kicked, 2010 onward
(about 8.5k each). Sleeper's stat definitions, checked by rebuilding league points and comparing
with Sleeper's league-scored actuals for 2018-2025: kickers match exactly in 99.4% of games;
defenses in 82%, within 2 points in 95.5% (points allowed excludes the opponent's defensive and
special-teams TDs; defensive and special-teams TDs both count). Tests: unique `(game_id, team)` and
`(game_id, gsis_id)`; `pts_allowed` not null.

### `int_sleeper_kdef` (decision 0021)
Sleeper's weekly K and DEF projections and league-scored actuals from the draft helper's marts, the
benchmark for the K/DEF model. A defense's Sleeper ID is its team code; a kicker's comes from
`int_player_xwalk`. Test: unique `(sleeper_id, season, week, league_id)`.

### `int_team_game_situations`
One row per team per regular-season game played, from play-by-play: all, neutral-situation and
red-zone plays and pass plays; red-zone trips (drives that reached the opponent's 20) and those
ending in a touchdown; red-zone pass and rush touchdowns; and the defense's numbers allowed in the
same terms. Neutral = 1st or 2nd down, quarters 1-3, score within 7. Excludes two-point tries,
kneels and spikes. Tests: unique `(game_id, team)`; every played team-game that kicked off more than
36 hours before the build has a row (`team_games_have_situations`; a game's score can reach the
schedule before its play-by-play, as on 2026-11-09). League averages check out: neutral pass rate 52-54%, red-zone
touchdown rate 55-59%, 64-66 plays a game (2012, 2018, 2024).

### `int_player_game_depth`
Each QB, RB, WR and TE's pregame depth chart spot per regular-season game, upcoming games included.
Through 2024: the weekly chart (known 24 hours before the week's first kickoff), tier = depth level.
From 2025: the last daily snapshot before kickoff (3WR 1TE grouping); WR ranks run across the three
receiver spots, so WR tier = ceil(rank / 3); other positions use the rank. A player listed twice
keeps his best tier. Covers 91% of played player-games through 2024 and 98% from 2025. Tier
separates usage as expected (2016-2026): RB carry share 0.52 / 0.24 / 0.13 by tier, WR target
share 0.185 / 0.076 / 0.051. Test: unique `(game_id, gsis_id)`.

### `int_player_game_status`
One row per QB, RB, WR or TE on a team's weekly roster per regular-season game (statuses ACT,
INA, RES, PUP, SUS), 2010 onward: 141.8k rows.

| Column | Meaning |
|---|---|
| `roster_status` | nflverse weekly roster status |
| `injury_status` | last injury report status known before kickoff, or null |
| `practice_status` | that report's last practice participation: DNP, Limited, Full, or null (decision 0017) |
| `expected_active_lock` | ACT and not Out: known after inactives post, about 90 minutes before kickoff |
| `expected_active_midweek` | ACT or INA, and not Out or Doubtful: the injury report alone |
| `played` | has a stat line in the game. An outcome, used only to add placeholder rows. |
| `sleeper_projected_points` | Sleeper's stored projection that week, via `int_player_xwalk`; null before 2018 or unmatched |

Checked 2016-2025: INA players played 0% of the time; ACT players reported Out played 0.1%.
Tests: unique `(game_id, gsis_id)`; `practice_status` in DNP, Limited, Full. Practice status is
known for 99.6% of Questionable players in 2016-2018 and 98.1% in 2019-2025.

### Raw: `nflm_raw.kalshi_markets` and `nflm_raw.kalshi_game_lines`
Written by `nflm record-lines` every hour on the VM, append-only, partitioned by
`DATE(snapshot_at)`, clustered by `event`. Shared by laptops and the VM (decision 0011).

- `kalshi_markets`: one row per open market per snapshot. Series (`KXNFLSPREAD`, `KXNFLTOTAL`,
  `KXNFLGAME`), ticker, team code, strike, yes bid, ask and last price in dollars, volume, open
  interest, status, the market's expected end time.
- `kalshi_game_lines`: one row per game per snapshot, derived in `lines.game_lines`: away and home
  (Kalshi codes), median home margin, median total, home win probability (winner mids normalized
  over both teams), and how many ladder markets had both a bid and an ask.

Spread and total ladders open about a week before a game; winner markets open earlier. Earlier
snapshots have a win probability but no spread or total.

### Raw: `nflm_raw.kalshi_player_props`
Written by the same hourly `nflm record-lines` run, append-only, partitioned by `DATE(snapshot_at)`,
clustered by `event` (decision 0015). One row per open player-prop market per snapshot, about
4,400 an hour during the season.

- Series in `props.SERIES`: touchdowns (`KXNFLTD`, 1+/2+/3+), first touchdown (`KXNFLFIRSTTD`),
  receiving, rushing, rushing-plus-receiving and passing yards, receptions, rushing and passing
  attempts, completions, passing TDs, interceptions, fantasy points (`KXNFLFFPTS`, players and D/ST)
  and team totals (`KXNFLTEAMTOTAL`).
- Columns: ticker and title as Kalshi wrote them; `team` (Kalshi code, from the ticker);
  `player` (from the subtitle; null for team totals); `kalshi_player_id`; `floor_strike` (a "40+"
  market is P(value > 39.5)); `strike_type`; yes bid, ask and last price in dollars; volume; open
  interest; status; expected end and close times.
- First-TD markets have no strike, and include a "no touchdown" outcome with no team.
- Not matched to gsis IDs yet. Match by name and team when the history is first used, keeping
  `kalshi_player_id` for a crosswalk; drop ambiguous matches (0004).

### Raw: `nflm_raw.projection_snapshots`
Written by `nflm log-projections` (decision 0019), append-only, partitioned by `DATE(snapshot_at)`,
clustered by `week` and `position`. One row per player Sleeper lists per snapshot (about 3,200):
exactly the league tool's table, scored with the league's own settings.

- Model: `proj` (shown), `center` (expected points), `p10`/`p50`/`p90`, `ours`, `sleeper` (Sleeper's
  live projection at that moment), `blend_w`, `blend_shift`, `blend_matchup`, `q_play`, `q_mult`.
- Context: `injury_status` (Sleeper), `practice_status` (nflverse), `flag`, `role_label`, lines,
  `kickoff_utc` (every player on a team playing that week; null on byes and for free agents).
- Provenance: `model_card_sha`, `git_commit`, `scoring_sha`, `league_id`, `dbt_target`. Only
  `dbt_target = 'prod'` rows count in the forward test; laptop rows are marked `dev`.
- Evaluation (fixed in 0019): each player-game's last prod snapshot before kickoff, against
  league-scored actuals in `ff_marts`.

### `int_kalshi_game_lines`
Every snapshot matched to its nflverse game on the Eastern game date and away+home codes
(Kalshi's `LAR` and `JAC` are nflverse's `LA` and `JAX`). Adds `hours_to_kickoff`, `is_pregame`,
implied points and nflverse's latest line. Test: unique `(game_id, snapshot_at)`; a separate test
warns on recorded games that match no nflverse game.

### `fct_kalshi_closing_lines`
One row per game with a pregame snapshot: the last pregame spread and total from a full ladder, the
last pregame win probability, nflverse's closing line, and the differences. Test: unique `game_id`.
First check (2026-10-22, 14 week-7 games about 3 days out): Kalshi's medians were within 0.75
points of nflverse's lines.

### `fct_player_game_inputs`
`int_player_games` joined to the team's row in `int_team_games` (columns prefixed `team_`)
and to Sleeper's projection and actual through the crosswalk. Sleeper columns are null before
2018 or for unmatched players. Test: unique `(game_id, gsis_id)`.

## Coverage (checked 2026-10-21)

| Item | Coverage |
|---|---|
| Player games | 86.7k rows, 2010 to 2026 week 6 |
| Lines | every regular-season game 2010 onward has a spread and total |
| Sleeper projection matched | 2018 onward; 3,363 of 5,188 player games in 2018 (65%), 84% to 92% each season 2019-2025 |
| Crosswalk | all but 1 to 5 of about 4,900 played player-weeks per season 2018-2025 |
| Scoring parity | our points from nflverse stats vs Sleeper's league-scored actuals: mean gap 0.03 points; 22 to 43 rows a season differ by more than 1 |

## Facts that are easy to get wrong

- **Relocated teams in play-by-play.** nflverse play-by-play uses today's codes (LA, LAC, LV) in
  every season; schedules and player stats use the code of the time (STL through 2015, SD through
  2016, OAK through 2019). `macros/team_code_asof.sql` maps them. Before 2026-10-23 the red-zone
  totals in `int_team_games` were zero for those teams and seasons.

- **Roster status before 2016.** nflverse weekly rosters have no game-day `INA` status before 2016,
  and 18% of 2010-2015 player games have no roster row. Availability is tuned on 2016-2018 only.

- **Late lines.** If sports_db's loader misses game days, a played game's lines are first stored
  after kickoff. sports_db keeps that late `lines_known_at` on purpose. Here those rows only feed
  team-volume training as history, which is what closing lines are in the backtest, so the
  `lines_before_kickoff` test warns instead of failing (decision 0008). On 2026-10-21 that was
  29 games (58 team rows) in 2026 weeks 5 and 6.
- **Staleness.** Stats are only as fresh as sports_db's last daily load. `nflm league` prints a note
  when stats end before last week.
- **Team codes.** nflverse uses `LA` for the Rams and `JAX` for Jacksonville. Sleeper uses `LAR`;
  Kalshi uses `LAR` and `JAC`. Maps live in `sleeper.TEAM_TO_NFLVERSE` and `lines.NFLVERSE_TO_KALSHI`.
- **Sleeper's own `gsis_id`** is filled for only about a third of active skill players, so the
  crosswalk comes from nflverse rosters, with Sleeper's field as a fallback for new players.
- **Players who did not play** have no row in `int_player_games`. The backtest scores only games
  played; inactive players are not part of the error numbers.
- **Positions.** A player's position is nflverse's position in that game. Live rows use the
  player's last nflverse position, not Sleeper's.
- **Sleeper projections are backfilled, after inactives.** For Questionable regulars in 2019-2025,
  a stored projection exists for 96% of those who played and 15% of those who sat (median 10.5 vs
  3.1 points). So the stored history knows who sat: it makes Sleeper a slightly harder benchmark
  than what a user saw midweek, and it cannot score players who sat (decision 0017).

- **Kalshi history starts 2026-10-22 (player props 2026-10-23).** Earlier seasons have no recorded snapshots, and missed
  hours cannot be filled in. Snapshots after kickoff are recorded too (markets trade during the
  game); only `is_pregame` rows are pregame information.

## Local cache

`data/cache/` holds `player_games.parquet`, `team_games.parquet`, `xwalk.parquet`,
`player_status.parquet` and
`sleeper_players.json` (refreshed after 24 hours). Delete the folder or pass `--refresh` after
`dbt build` so Python sees new rows.
